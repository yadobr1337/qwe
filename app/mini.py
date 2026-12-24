"""Private Telegram Mini App. No portal cookies or administrator privileges."""

import base64
import json
from email_validator import EmailNotValidError, validate_email
from . import payments
import hashlib
import io
import re
import secrets
import time
from urllib.parse import parse_qsl, urlsplit

import qrcode
from aiogram.utils.web_app import safe_parse_webapp_init_data
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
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
    if name not in ("mini.css", "mini.js", "Inter.ttf", "payment.js"):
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
        widget = bool(await yoo.shop_url(s, cfg))
        store = await yoo.current(s) if widget else None
        pending = await one(
            s,
            """select o.id,o.reserve_until,o.yoo_method from orders o join consents c on c.uid=o.uid and c.version='order-v1:'||o.id and c.channel='mini'
        where o.uid=:uid and o.currency='RUB' and o.status='pending' limit 1""",
            uid=uid,
        )
        offer = await promo.selected(s, uid)
        rows = await many(
            s,
            """select * from tariffs where enabled and not archived and ((:widget and price>0) or (not :widget and stars between 1 and 10000)) order by period_months*30+period_days,id""",
            widget=widget,
        )
    for row in [] if cfg.get("sales_locked") and not widget else rows:
        count = max(
            row["devices"],
            user["devices"] or int(cfg["devices"]),
            (sub.get("devices") or 0) if active else 0,
        )
        try:
            q = core.quote(row, "RUB" if widget else "XTR", count, cfg)
        except core.Problem:
            continue
        plans.append(
            dict(
                id=row["id"],
                term=t.term(row),
                devices=count,
                amount=promo.price(q["amount"], offer),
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
        widget=widget,
        receipts=bool(store and store.receipts),
        methods=list(store.methods) if store else [],
        pending=pending["id"] if pending else None,
        pending_until=pending["reserve_until"]
        if pending and not pending["yoo_method"]
        else None,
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


@router.get("/payment-return", response_class=HTMLResponse)
@router.get("/sbp-return", response_class=HTMLResponse)
async def sbp_return():
    return """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>1VPN · Оплата</title><body style="background:#101b32;color:white;font:18px/1.5 system-ui;padding:24px">
    <h1>Проверка оплаты</h1><p>Вернитесь в 1VPN и нажмите «Проверить оплату». Если банк уже списал деньги, повторно платить не нужно.</p>
    <a style="color:#a5f3d0" href="https://t.me/the1vpnRU_bot">Вернуться в Telegram</a></body></html>"""


class Selection(BaseModel):
    method: str = "bank_card"
    tariff: int = Field(gt=0, lt=10**9)
    email: str = Field(default="", max_length=254)


class BrowserTicket(BaseModel):
    ticket: str = Field(pattern=r"^[a-f0-9]{64}$")


class RedirectOption(BaseModel):
    ticket: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Approval(RedirectOption):
    nonce: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")
    accept: bool = False


async def purchaser(request):
    uid, _, cfg = await owner(request)
    await portal_auth.limit(f"mini:purchase:{uid}", 12)
    async with tx() as s:
        if not await yoo.shop_url(s, cfg):
            raise HTTPException(409, "Продажи сейчас приостановлены.")
        return uid, await yoo.current(s)


@router.post("/review")
async def review(request: Request, body: Selection):
    uid, store = await purchaser(request)
    if body.method not in store.methods:
        raise HTTPException(409, "Этот способ оплаты недоступен.")
    email = None
    if store.receipts:
        try:
            email = validate_email(
                body.email, check_deliverability=False, allow_smtputf8=False
            ).ascii_email
        except EmailNotValidError:
            raise HTTPException(422, "Проверьте адрес для чека.") from None
    nonce = secrets.token_urlsafe(32)
    terms = await portal.panel(
        uid,
        core.checkout(
            uid,
            body.tariff,
            "RUB",
            nonce,
            email,
            widget=True,
            review=True,
            yoo_method=body.method,
        ),
    )
    await redis.set(f"mini:review:{uid}:{nonce}", json.dumps([terms, email]), ex=600)
    return dict(
        nonce=nonce,
        method=body.method,
        term=t.term(dict(period_days=terms["days"], period_months=terms["months"])),
        traffic=t.data_size(terms["traffic"])
        if terms["traffic"]
        else "Без ограничений",
        devices=terms["devices"],
        amount=terms["amount"],
        renewal=terms["renewal"],
        promo=terms["promo"],
    )


@router.post("/pay")
async def pay(request: Request, body: Approval):
    uid, _ = await purchaser(request)
    raw = await redis.get(f"mini:review:{uid}:{body.nonce}")
    if not raw or not body.accept:
        raise HTTPException(409, "Подтвердите условия заказа заново.")
    terms, email = json.loads(raw)
    order = await portal.panel(
        uid,
        core.checkout(
            uid,
            terms["tariff"],
            "RUB",
            body.nonce,
            email,
            widget=True,
            confirmed_terms=terms,
            yoo_method=terms["method"],
            expected_amount=terms["amount"],
        ),
    )
    return await payment_state(uid, order["id"], body.ticket)


@router.post("/payment/{oid}")
async def payment(request: Request, oid: str, body: RedirectOption | None = None):
    uid, _, _ = await owner(request)
    await portal_auth.limit(f"mini:status:{uid}", 20)
    return await payment_state(uid, oid, body.ticket if body else None)


async def payment_state(uid, oid, ticket=None):
    url = None
    sql = """select o.status,o.amount,o.yoo_method,o.reserve_until>now() fresh from orders o join consents c on c.uid=o.uid and c.version='order-v1:'||o.id and c.channel='mini'
        where o.uid=:uid and o.id=:oid and o.currency='RUB'"""
    async with tx() as s:
        order = await one(s, sql, uid=uid, oid=oid)
    if not order:
        raise HTTPException(404, "Заказ не найден.")
    if order["status"] == "pending":
        try:
            url = await payments.check(oid)
        except (RuntimeError, core.Problem):
            raise HTTPException(
                503, "ЮKassa не подтвердила статус. Обновите кабинет и проверьте заказ."
            ) from None
        async with tx() as s:
            order = await one(s, sql, uid=uid, oid=oid)
    if order["yoo_method"] in ("sbp", "bank_card"):
        if url and order["status"] == "pending" and order["fresh"]:
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or parsed.hostname not in ("yoomoney.ru", "yookassa.ru")
                or parsed.port not in (443, None)
                or parsed.username
                or parsed.password
            ):
                raise HTTPException(503, "Не удалось проверить ссылку ЮKassa.")
        else:
            url = None
        if ticket:
            await redis.set("mini:browser:" + ticket, url or "-", nx=True, ex=90)
        return dict(
            id=oid,
            status=order["status"],
            amount=order["amount"],
            payment_url=url,
            sbp_url=url if order["yoo_method"] == "sbp" else None,
            method=order["yoo_method"],
        )
    token = (
        await redis.get("widget:" + oid)
        if order["status"] == "pending" and order["fresh"]
        else None
    )
    return dict(
        id=oid, status=order["status"], amount=order["amount"], confirmation_token=token
    )


@router.get("/continue", response_class=HTMLResponse)
async def browser_page():
    return HTMLResponse(
        """<!doctype html><html lang="ru"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>1VPN · Оплата</title><body style="background:#101b32;color:white;font:18px/1.5 system-ui;padding:24px">
    <h1>1VPN</h1><p role="status">Открываем оплату в ЮKassa…</p>
    <script src="/mini/static/payment.js"></script></body></html>""",
        headers={
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        },
    )


@router.post("/continue")
async def browser_redirect(body: BrowserTicket):
    url = await redis.getdel("mini:browser:" + body.ticket)
    return {"ready": bool(url), "url": url if url and url != "-" else None}
