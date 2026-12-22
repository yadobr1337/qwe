"""Telegram OIDC with PKCE. Sessions and one-time challenges live in Redis."""

import asyncio
import base64
import hashlib
import json
import secrets
import time
import re
from html import escape
from urllib.parse import urlencode

import httpx
import jwt
import pyotp
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, JSONResponse, HTMLResponse

from . import core
from .config import admins, env, redis

router = APIRouter(prefix="/portal")
issuer = "https://oauth.telegram.org"
keys = jwt.PyJWKClient(issuer + "/.well-known/jwks.json", timeout=6)
cookie = "__Host-cabinet"
state_cookie = "__Host-login"
ttl = 3600


def origin(req):
    host = "https://" + req.headers.get("host", "")
    if host not in {
        env(k).rstrip("/") or env("PUBLIC_URL").rstrip("/")
        for k in ("SITE_URL", "ADMIN_URL")
    }:
        raise HTTPException(403, "Неверный адрес сайта.")
    return host


def equal(a, b):
    return secrets.compare_digest(a.encode(), b.encode())


async def limit(key, n):
    k = "portal:rate:" + key + ":" + str(int(time.time()) // 60)
    if await redis.incr(k) > n:
        raise HTTPException(429, "Повторите через минуту.")
    await redis.expire(k, 90)


def set_cookie(resp, k, v, seconds):
    resp.set_cookie(k, v, max_age=seconds, secure=True, httponly=True, samesite="lax")


@router.get("/login")
async def login(request: Request, admin: bool = False):
    base = origin(request)
    await limit("login:" + request.client.host, 20)
    if not env("TELEGRAM_CLIENT_ID") or not env("TELEGRAM_CLIENT_SECRET"):
        if not code_login_enabled():
            return RedirectResponse("/?error=setup", 303)
        return login_page(admin)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    await redis.set("oidc:" + state, json.dumps([base, verifier, admin]), ex=300)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    r = RedirectResponse(
        issuer
        + "/auth?"
        + urlencode(
            dict(
                client_id=env("TELEGRAM_CLIENT_ID"),
                redirect_uri=base + "/portal/callback",
                scope="openid profile",
                response_type="code",
                code_challenge_method="S256",
                code_challenge=challenge,
                state=state,
            )
        ),
        303,
    )
    set_cookie(r, state_cookie, state, 300)
    return r


def verify(raw):
    key = keys.get_signing_key_from_jwt(raw)
    claims = jwt.decode(
        raw,
        key.key,
        algorithms=["RS256", "ES256"],
        issuer=issuer,
        audience=env("TELEGRAM_CLIENT_ID"),
        options={"require": ["exp", "iat", "sub", "id"]},
    )
    if not 0 < int(claims["id"]) < 2**52 or time.time() - claims["iat"] > 300:
        raise ValueError()
    return claims


@router.get("/callback")
async def callback(request: Request, state: str = "", code: str = ""):
    base = origin(request)
    bad = RedirectResponse("/?error=login", 303)
    if not state or not equal(request.cookies.get(state_cookie, ""), state):
        return bad
    data = await redis.getdel("oidc:" + state)
    if not data or not code:
        return bad
    host, verifier, admin = json.loads(data)
    if host != base:
        return bad
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(
                issuer + "/token",
                auth=(env("TELEGRAM_CLIENT_ID"), env("TELEGRAM_CLIENT_SECRET")),
                data=dict(
                    grant_type="authorization_code",
                    code=code,
                    redirect_uri=base + "/portal/callback",
                    code_verifier=verifier,
                    client_id=env("TELEGRAM_CLIENT_ID"),
                ),
            )
            response.raise_for_status()
            raw = response.json()["id_token"]
            claims = await asyncio.to_thread(verify, raw)
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, TypeError, KeyError):
        return bad
    if not await redis.set(
        "seen:" + hashlib.sha256(raw.encode()).hexdigest(), "1", nx=True, ex=360
    ):
        return bad
    uid = int(claims["id"])
    await core.register(uid, claims.get("preferred_username"))
    user = dict(
        uid=uid,
        host=base,
        name=claims.get("name") or str(uid),
        picture=claims.get("picture"),
        csrf=secrets.token_urlsafe(32),
        verified=False,
    )
    return await issue(request, user, "/admin" if admin and uid in admins else "/")


def session_key(req):
    return "portal:sid:" + req.cookies.get(cookie, "")


async def issue(req, user, target=None):
    sid = secrets.token_urlsafe(32)
    resp = RedirectResponse(target, 303) if target else JSONResponse({"ok": True})
    await redis.delete(session_key(req))
    await redis.set(
        "portal:sid:" + sid, json.dumps(user), ex=900 if user["verified"] else ttl
    )
    set_cookie(resp, cookie, sid, 900 if user["verified"] else ttl)
    resp.delete_cookie(state_cookie, secure=True, httponly=True)
    return resp


async def identity(req: Request, optional=False):
    raw = await redis.get(session_key(req))
    if not raw:
        if optional:
            return None
        raise HTTPException(401, "Войдите заново.")
    user = json.loads(raw)
    if user["host"] != origin(req):
        raise HTTPException(403)
    if req.method not in ("GET", "HEAD"):
        if req.headers.get("origin") != user["host"] or not equal(
            req.headers.get("x-csrf-token", ""), user["csrf"]
        ):
            raise HTTPException(403, "Обновите страницу.")
        await limit("write:" + str(user["uid"]), 30)
    return user


@router.get("/session")
async def session(request: Request):
    u = await identity(request, True)
    result = (
        dict(u, admin=u["uid"] in admins)
        if u
        else {"uid": None, "verified": False, "admin": False}
    )

    if env("ADMIN_ONLY") == "1" and code_login_enabled():
        result["bot"] = env("LOGIN_BOT_NAME")
    return result


@router.post("/logout")
async def logout(request: Request):
    await identity(request)
    await redis.delete(session_key(request))
    r = JSONResponse({"ok": True})
    r.delete_cookie(cookie, secure=True, httponly=True)
    return r


def admin_host(req):
    return origin(req) == (
        env("ADMIN_URL").rstrip("/") or env("PUBLIC_URL").rstrip("/")
    )


async def admin_uid(request: Request):
    u = await identity(request)
    if not admin_host(request) or u["uid"] not in admins or not u["verified"]:
        raise HTTPException(403, "Нужно подтверждение входа.")
    return u["uid"]


@router.post("/totp")
async def totp(request: Request):
    u = await identity(request)
    uid = u["uid"]
    if not admin_host(request) or uid not in admins:
        raise HTTPException(403)
    await limit("totp:" + str(uid), 5)
    secret = env(f"ADMIN_TOTP_{uid}")
    code = str((await request.json()).get("code", ""))
    if (
        not secret
        or not code.isascii()
        or not pyotp.TOTP(secret).verify(code)
        or not await redis.set(
            f"totp:{uid}:{int(time.time()) // 30}", "1", ex=65, nx=True
        )
    ):
        raise HTTPException(403, "Проверьте код или дождитесь нового.")
    return await issue(request, dict(u, verified=True))


def code_login_enabled():
    return bool(re.fullmatch(r"[a-zA-Z0-9_]{5,32}", env("LOGIN_BOT_NAME"))) and not (
        env("TELEGRAM_CLIENT_ID") and env("TELEGRAM_CLIENT_SECRET")
    )


def pin_key(pin):
    return "portal:code:" + hashlib.sha256(pin.encode()).hexdigest()


async def login_code(uid, name):
    if not code_login_enabled():
        return None
    if not await redis.set("portal:login-rate:" + str(uid), "1", ex=15, nx=True):
        return "Запросите новый код через 15 секунд."
    pin = secrets.token_urlsafe(16)
    await redis.set(pin_key(pin), json.dumps([uid, name]), ex=180, nx=True)
    site = escape(env("SITE_URL") or env("PUBLIC_URL"))
    return f"<b>Вход в 1VPN</b>\n\nКод действует 3 минуты для {site}\n<code>{pin}</code>\n\nНикому не сообщайте код. Введите его только на сайте 1VPN."


def login_page(admin, failed=False):
    target = "/portal/code" + ("?admin=1" if admin else "")
    bot = env("LOGIN_BOT_NAME")
    notice = (
        "Код недействителен. Запросите новый код."
        if failed
        else "Код действует 3 минуты."
    )
    return HTMLResponse(
        f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Вход в 1VPN</title>
    <link rel="stylesheet" href="/portal/static/portal.css"></head><body>
    <header><a class="brand" href="/">1<span>/</span>VPN</a></header><main><section class="box">
    <h2>Вход через Telegram</h2><p>Откройте бота и нажмите «Запустить» или отправьте /login в личном чате.</p>
    <a class="btn" target="_blank" rel="noopener noreferrer" href="https://t.me/{bot}?start=login">Открыть @{bot}</a>
    <form method="post" action="{target}"><p>{notice}</p><label>Код из Telegram
    <input required name="code" maxlength="24" autocomplete="one-time-code" autocapitalize="off" spellcheck="false"></label>
    <div class="actions"><button class="primary">Войти</button></div></form></section></main></body></html>""",
        headers={
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
            "Cache-Control": "no-store",
        },
    )


@router.post("/code")
async def exchange(request: Request, admin: bool = False):
    from urllib.parse import parse_qs

    host = origin(request)
    if (
        not code_login_enabled()
        or request.headers.get("origin") != host
        or request.headers.get("content-type", "").split(";")[0]
        != "application/x-www-form-urlencoded"
    ):
        raise HTTPException(403)
    await limit("pin:" + request.client.host, 10)
    data = await request.body()
    if len(data) > 128:
        raise HTTPException(400)
    pin = parse_qs(data.decode("ascii", "ignore")).get("code", [""])[0].strip()
    raw = (
        await redis.getdel(pin_key(pin))
        if re.fullmatch(r"[\w-]{22}", pin, re.ASCII)
        else None
    )
    if not raw:
        return login_page(admin, True)
    uid, name = json.loads(raw)
    user = dict(
        uid=uid,
        host=host,
        name=name or str(uid),
        picture=None,
        csrf=secrets.token_urlsafe(32),
        verified=False,
    )
    return await issue(request, user, "/admin" if admin and uid in admins else "/")


async def admin_link(uid):
    """Issue a single-use first factor only for an authenticated private bot chat."""
    base = (env("ADMIN_URL") or env("PUBLIC_URL")).rstrip("/")
    if uid not in admins or not base.startswith("https://"):
        return None
    token = secrets.token_urlsafe(32)
    key = "admin:" + pin_key(token)
    if not await redis.set(key, json.dumps([uid, base]), nx=True, ex=180):
        return None
    return base + "/admin#login=" + token


@router.post("/admin-link")
async def open_admin(request: Request):
    base = origin(request)
    if (
        not admin_host(request)
        or request.headers.get("origin") != base
        or request.headers.get("x-1vpn-login") != "1"
    ):
        raise HTTPException(403, "Откройте ссылку из личного чата с ботом.")
    await limit("admin-link:" + request.client.host, 25)
    data = await request.body()
    if not re.fullmatch(rb"[A-Za-z0-9_-]{43}", data):
        raise HTTPException(400, "Некорректная ссылка.")
    raw = await redis.getdel("admin:" + pin_key(data.decode()))
    if not raw:
        raise HTTPException(410, "Ссылка устарела или уже использована.")
    uid, host = json.loads(raw)
    if host != base or uid not in admins:
        raise HTTPException(403, "Вход недоступен.")
    return await issue(
        request,
        dict(
            uid=uid,
            host=base,
            name=str(uid),
            picture=None,
            csrf=secrets.token_urlsafe(32),
            verified=False,
        ),
    )
