"""Public website and authenticated owner-only account API."""

import io
import re
from pathlib import Path
from uuid import UUID

import qrcode
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import core, payments, portal_auth, templates as t, rw
from .config import demo, env, admins
from .db import Problem, tx, one, many, settings, alert

router = APIRouter()
router.include_router(portal_auth.router)
site = Path(__file__).parent / "site"
security = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' https://*.telesco.pe https://*.telegram.org; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


@router.get("/")
async def home():
    return FileResponse(site / "index.html", headers=security)


@router.get("/portal/static/{name}")
async def static(name: str):
    if name == "hero.jpg":
        return FileResponse(site.parents[1] / "assets/banners/hero.jpg")
    if name not in ("portal.js", "portal.css", "Inter.ttf", "OFL.txt"):
        raise HTTPException(404)
    return FileResponse(site / name)


async def account(uid):
    async with tx() as s:
        cfg = await settings(s)
        user = (
            await one(
                s,
                """select blocked,trial_used_at,devices,exists(select 1 from consents where uid=:u and version=:v) accepted from users where id=:u""",
                u=uid,
                v=cfg["offer_version"],
            )
            if uid
            else {}
        )
        if uid and not user:
            raise HTTPException(401)
        tariffs = await many(
            s,
            """select id,price,devices,max_devices,extra_price,period_days,period_months from tariffs where enabled and not archived and price>0 order by period_months*30+period_days""",
        )
    for plan in tariffs:
        plan["minimum"] = max(
            plan["devices"], user.get("devices") or int(cfg["devices"])
        )
    links = {
        k: cfg[k]
        for k in "support offer_url privacy_url channel_url ios android windows macos linux androidtv".split()
        if t.link(cfg.get(k, ""))
    }
    for platform in "ios android windows macos linux androidtv".split():
        key = platform + "_app"
        link = cfg.get(key, env(key.upper()))
        if t.link(link):
            links[key] = link
    test_terms = demo() and cfg["offer_url"] == "terms"
    notice = ""
    if user.get("blocked") or (demo() and uid and uid not in admins):
        notice = "Доступ ограничен. Обратитесь в поддержку."
    elif cfg["maintenance"] == "1":
        notice = cfg["notice"] or "Технические работы"
    return dict(
        links=links,
        plans=tariffs,
        accepted=bool(user.get("accepted") and ("offer_url" in links or test_terms)),
        version=cfg["offer_version"],
        terms=re.sub("<[^>]+>", "", t.TRIAL_TERMS) if test_terms else "",
        notice=notice,
        trial=int(cfg["trial_hours"])
        if cfg["trial_enabled"] == "1" and not user.get("trial_used_at")
        else 0,
        slot=int(cfg["slot_price"]),
        paused=cfg["paused"] == "1",
        demo=demo(),
        receipts=env("YOOKASSA_RECEIPTS") == "1",
    )


async def owner(request, consent=True):
    uid = (await portal_auth.identity(request))["uid"]
    data = await account(uid)
    if data["notice"] or (consent and not data["accepted"]):
        raise HTTPException(403, data["notice"] or "Примите действующие условия.")
    return uid


@router.get("/portal/info")
async def info(request: Request):
    u = await portal_auth.identity(request, True)
    return await account(u and u["uid"])


async def panel(uid, coro):
    try:
        return await coro
    except Problem as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        async with tx() as s:
            await alert(
                s, f"portal:sync:{uid}", "Ошибка синхронизации кабинета с панелью."
            )
        raise HTTPException(
            503, "Не удалось связаться с панелью. Повторите позже."
        ) from None


@router.get("/portal/subscription")
async def subscription(request: Request):
    uid = await owner(request)
    await portal_auth.limit(f"sync:{uid}", 12)
    sub = await panel(uid, core.sync(uid))
    if not sub:
        return {"active": False}
    async with tx() as s:
        last = await one(
            s,
            """select t.max_devices, t.extra_price from orders o join tariffs t on t.id=o.months
            where o.uid=:uid and o.delivery='done' and o.months>0 order by o.activated_at desc limit 1""",
            uid=uid,
        )
        default_slot = int((await settings(s))["slot_price"])
    result = {k: sub.get(k) for k in ("expires_at", "devices", "traffic")}
    result.update(
        active=t.active(sub),
        trial=sub["trial"],
        slot=last["extra_price"] if last else default_slot,
        max_devices=last["max_devices"] if last else 1000,
    )
    if result["active"]:
        devices = await panel(uid, rw.devices(sub["remote"]))
        await owner(request)
        result["list"] = [
            dict(name=t.device_name(d), key=t.token(d["hwid"])) for d in devices
        ]
        if t.link(sub.get("url", "")):
            result["url"] = sub["url"]
    return result


@router.get("/portal/qr")
async def qr(request: Request):
    sub = await subscription(request)
    if not sub.get("url"):
        raise HTTPException(404)
    out = io.BytesIO()
    qrcode.make(sub["url"]).save(out, format="PNG")
    return Response(out.getvalue(), media_type="image/png", headers=security)


@router.get("/portal/history")
async def history(request: Request, page: int = 0):
    uid = await owner(request)
    async with tx() as s:
        return await many(
            s,
            """select id,months,amount,currency,status,delivery,devices,created_at,trial,period_days,period_months from orders where uid=:u order by created_at desc,id limit 11 offset :o""",
            u=uid,
            o=max(0, min(page, 100000)) * 10,
        )


@router.post("/portal/accept")
async def accept(request: Request):
    uid = await owner(request, False)
    try:
        await core.accept(uid, (await request.json()).get("version"), "web")
    except Problem as exc:
        raise HTTPException(409, str(exc)) from None
    return {"ok": True}


@router.post("/portal/trial")
async def trial(request: Request):
    uid = await owner(request)
    await panel(uid, core.trial(uid))
    return {"ok": True}


@router.post("/portal/unlink")
async def unlink(request: Request):
    uid = await owner(request)
    key = (await request.json()).get("key")
    for d in await panel(uid, core.devices(uid)):
        if t.token(d["hwid"]) == key:
            await panel(uid, core.unlink(uid, d["hwid"]))
            return {"ok": True}
    raise HTTPException(404, "Устройство уже отвязано.")


class Purchase(BaseModel):
    request_id: UUID
    plan: int = Field(ge=0, lt=2**31)
    devices: int = Field(ge=1, le=1000)
    amount: int = Field(gt=0, lt=2**31)
    email: str = Field(default="", max_length=254)


@router.post("/shop/checkout")
async def checkout(request: Request, data: Purchase):
    uid = await owner(request)
    if demo() or not env("YOOKASSA_SHOP_ID") or not env("YOOKASSA_SECRET_KEY"):
        raise HTTPException(403, "Оплата пока недоступна.")
    try:
        email = (
            validate_email(
                data.email, check_deliverability=False, allow_smtputf8=False
            ).ascii_email
            if env("YOOKASSA_RECEIPTS") == "1"
            else None
        )
    except EmailNotValidError:
        raise HTTPException(400, "Проверьте адрес для чека.") from None
    order = await panel(
        uid,
        core.checkout(
            uid,
            data.plan,
            "RUB",
            str(data.request_id),
            email,
            devices=data.devices,
            expected_amount=data.amount,
        ),
    )
    return await resume(request, UUID(order["id"]))


@router.post("/shop/continue/{oid}")
async def resume(request: Request, oid: UUID):
    uid = await owner(request)
    async with tx() as s:
        if demo() or (await settings(s))["paused"] == "1":
            raise HTTPException(403, "Оплата временно недоступна.")
        pending = await one(
            s,
            "select id from orders where uid=:u and id=:i and currency='RUB' and status='pending'",
            u=uid,
            i=str(oid),
        )
    if not pending:
        return {"url": None}
    try:
        url = await payments.check(str(oid))
    except (RuntimeError, Problem):
        raise HTTPException(
            503, "Платёж проверяется. Обновите историю позже."
        ) from None
    return {"url": url if url and t.link(url) else None}
