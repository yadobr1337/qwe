"""Telegram OIDC with PKCE. Sessions and one-time challenges live in Redis."""

import asyncio
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt
import pyotp
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, JSONResponse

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
        return RedirectResponse("/?error=setup", 303)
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
    return (
        dict(u, admin=u["uid"] in admins)
        if u
        else {"uid": None, "verified": False, "admin": False}
    )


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
