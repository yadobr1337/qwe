"""Private Telegram Mini App. No portal cookies or administrator privileges."""

import base64
import hashlib
import io
import re
import secrets
import time
from urllib.parse import parse_qsl

import qrcode
from aiogram.utils.web_app import safe_parse_webapp_init_data
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import core, promo, portal, portal_auth, rw, templates as t, yoo
from .config import admins, bot, demo, env, redis
from .db import many, one, settings, tx

router = APIRouter(prefix="/mini")
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors https://web.telegram.org https://webk.telegram.org https://webz.telegram.org; base-uri 'none'; form-action 'none'; object-src 'none'",
    "X-Content-Type-Options": "nosniff",
}
EXPIRED = "Закройте приложение и откройте его снова из меню бота."


@router.get("")
@router.get("/")
async def home():
    return FileResponse(portal.site / "mini.html", headers=HEADERS)


@router.get("/static/{name}")
async def static(name: str):
    if name not in ("mini.css", "mini.js", "Inter.ttf"):
        raise HTTPException(404)
    return FileResponse(portal.site / name, headers=HEADERS)


class Launch(BaseModel):
    data: str = Field(min_length=1, max_length=8192)


def session_key(token):
    return "mini:session:" + hashlib.sha256(token.encode()).hexdigest()


@router.post("/login")
async def login(body: Launch):
    try:
        pairs = parse_qsl(
            body.data, strict_parsing=True, keep_blank_values=True, max_num_fields=40
        )
        if len(dict(pairs)) != len(pairs) or any(
            not v or "\n" in k + v for k, v in pairs
        ):
            raise ValueError
        data = safe_parse_webapp_init_data(bot.token, body.data)
        if (
            not data.user
            or data.user.is_bot
            or data.user.id <= 0
            or not -30 <= time.time() - data.auth_date.timestamp() <= 300
        ):
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise HTTPException(401, EXPIRED) from None
    uid = data.user.id
    await portal_auth.limit(f"mini:login:{uid}", 12)
    await access(uid)
    if not await redis.set("mini:launch:" + data.hash, "1", nx=True, ex=340):
        raise HTTPException(401, EXPIRED)
    token = secrets.token_urlsafe(32)
    await redis.set(session_key(token), str(uid), ex=1800)
    return {"token": token}


async def access(uid):
    async with tx() as s:
        cfg = await settings(s, uid)
        user = await one(
            s,
            """select username,blocked,trial_used_at,devices,
            exists(select 1 from consents where uid=:u and version=:v) accepted
            from users where id=:u""",
            u=uid,
            v=cfg["offer_version"],
        )
    if (
        not user
        or not user["accepted"]
        or not cfg["offer_version"]
        or (not demo() and not t.link(cfg["offer_url"]))
    ):
        raise HTTPException(403, "Откройте /start в боте и примите условия.")
    if user["blocked"]:
        raise HTTPException(403, "Доступ ограничен. Обратитесь в поддержку.")
    if cfg["maintenance"] == "1" and uid not in admins:
        raise HTTPException(403, cfg["notice"] or "Технические работы")
    return user, cfg


async def owner(request):
    auth = request.headers.get("authorization", "")
    if not re.fullmatch(r"Bearer [\w-]{43}", auth):
        raise HTTPException(401, EXPIRED)
    raw = await redis.get(session_key(auth[7:]))
    if not raw:
        raise HTTPException(401, EXPIRED)
    uid = int(raw)
    user, cfg = await access(uid)
    return uid, user, cfg


@router.get("/account")
async def account(request: Request):
    uid, user, cfg = await owner(request)
    await portal_auth.limit(f"mini:sync:{uid}", 20)
    sub = await portal.panel(uid, core.sync(uid)) or {}
    active = t.active(sub)
    devices = await portal.panel(uid, rw.devices(sub["remote"])) if sub else []
    user, cfg = await access(uid)
    paused = cfg["paused"] == "1" or cfg["maintenance"] == "1"
    trial = (
        int(cfg["trial_hours"])
        if cfg["trial_enabled"] == "1"
        and not paused
        and not active
        and not user["trial_used_at"]
        else 0
    )
    plans = []
    async with tx() as s:
        shop = await yoo.shop_url(s, cfg)
        offer = await promo.selected(s, uid)
        rows = await many(
            s,
            """select * from tariffs where enabled and not archived and stars between 1 and 10000 order by period_months*30+period_days,id""",
        )
    for row in [] if cfg.get("sales_locked") else rows:
        count = max(
            row["devices"],
            user["devices"] or int(cfg["devices"]),
            (sub.get("devices") or 0) if active else 0,
        )
        try:
            q = core.quote(row, "XTR", count, cfg)
        except core.Problem:
            continue
        plans.append(
            dict(
                id=row["id"],
                term=t.term(row),
                devices=count,
                stars=promo.price(q["amount"], offer),
                original=q["amount"],
            )
        )
    url = sub.get("url") or ""
    return dict(
        uid=str(uid),
        username=user["username"],
        active=active,
        status=sub.get("status"),
        until=sub.get("expires_at"),
        traffic=sub.get("traffic"),
        limit=sub.get("devices"),
        trial=sub.get("trial", False),
        hours=trial,
        plans=plans,
        shop=shop,
        promo=offer,
        demo=demo(),
        paused=paused,
        slot=bool(
            active
            and not sub.get("trial")
            and sub.get("devices")
            and int(cfg["slot_stars"])
            and not cfg.get("sales_locked")
            and not demo()
            and not paused
        ),
        devices=[
            dict(
                name=t.device_label(devices, i),
                platform=d.get("platform"),
                version=d.get("osVersion"),
                key=t.token(d["hwid"]),
            )
            for i, d in enumerate(devices)
        ],
        url=url if active and t.link(url) else None,
        links={
            k: cfg[k]
            for k in (
                "support",
                "privacy_url",
                "test_url",
                "offer_url",
                "ios",
                "android",
                "windows",
                "macos",
            )
            if t.link(cfg.get(k, ""))
        },
        bot=env("LOGIN_BOT_NAME") or "the1vpnRU_bot",
    )


@router.post("/trial")
async def trial(request: Request):
    uid, _, _ = await owner(request)
    await portal_auth.limit(f"mini:trial:{uid}", 3)
    await portal.panel(uid, core.trial(uid))
    return {"ok": True}


@router.post("/unlink/{key}")
async def unlink(key: str, request: Request):
    uid, _, _ = await owner(request)
    await portal_auth.limit(f"mini:unlink:{uid}", 6)
    for d in await portal.panel(uid, core.devices(uid)):
        if t.token(d["hwid"]) == key:
            await portal.panel(uid, core.unlink(uid, d["hwid"]))
            return {"ok": True}
    raise HTTPException(409, "Устройство уже отвязано. Обновите список.")


@router.get("/history")
async def history(request: Request, page: int = 0):
    uid, _, _ = await owner(request)
    async with tx() as s:
        rows = await many(
            s,
            """select * from orders where uid=:u and (currency!='MANUAL' or demo)
        order by created_at desc,id limit 6 offset :offset""",
            u=uid,
            offset=5 * max(0, min(page, 100000)),
        )
    return dict(
        items=[
            dict(summary=re.sub("<[^>]+>", "", t.order(r).split("\n")[0]), id=r["id"])
            for r in rows[:5]
        ],
        more=len(rows) > 5,
    )


@router.get("/qr")
async def qr(request: Request):
    uid, _, _ = await owner(request)
    await portal_auth.limit(f"mini:qr:{uid}", 8)
    sub = await portal.panel(uid, core.sync(uid))
    if not sub or not t.active(sub) or not t.link(sub.get("url", "")):
        raise HTTPException(409, "Обновите подписку.")
    out = io.BytesIO()
    qrcode.make(sub["url"]).save(out, format="PNG")
    return {"image": base64.b64encode(out.getvalue()).decode("ascii")}


class PromoInput(BaseModel):
    code: str = Field(max_length=24)


@router.post("/promo")
async def use_promo(request: Request, data: PromoInput):
    uid, _, _ = await owner(request)
    await portal_auth.limit(f"mini:promo:{uid}", 10)
    try:
        return {"promo": await promo.apply(uid, data.code)}
    except core.Problem as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/data")
async def public_data():
    from . import legal

    return legal.page("Обработка данных", legal.NOTICE)


@router.get("/terms")
async def public_terms():
    from . import legal

    return legal.page(
        "Условия бесплатного доступа", legal.SERVICE + "\n\n" + legal.TEST
    )
