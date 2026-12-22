"""Telegram private cabinet. Payment updates bypass interactive access gates."""

import asyncio
import logging
from contextlib import suppress

from aiogram import Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from . import core, payments
from . import keyboards as kb
from . import templates as t
from .admin import handle_admin
from .config import admins, demo, env, preview
from .db import Problem, alert, many, one, settings, tx
from .navigation import show

logger = logging.getLogger(__name__)
dp = Dispatcher()


@dp.pre_checkout_query()
async def precheckout(query: PreCheckoutQuery):
    try:
        async with asyncio.timeout(6):
            ok = await payments.stars(
                query.from_user.id,
                query.invoice_payload,
                query.currency,
                query.total_amount,
            )
    except Exception as exc:  # noqa: BLE001 - avoid exposing service errors to users
        logger.warning("Checkout error %s", type(exc).__name__)
        ok = False
    await query.answer(ok=ok, error_message=None if ok else t.PAY_ERROR)


async def invoice(msg, order):
    if demo():
        raise Problem(t.DISABLED_PAY)
    if order["status"] != "pending":
        raise Problem(t.NOT_PENDING)
    period = t.PERIODS[order["months"]]
    await msg.answer_invoice(
        title=period,
        description=t.invoice(order),
        payload=order["id"],
        currency="XTR",
        provider_token="",
        start_parameter="subscription",
        prices=[LabeledPrice(label=period, amount=order["amount"])],
    )


async def history(uid, page):
    async with tx() as s:
        orders = await many(
            s,
            """select * from orders where uid=:u and (currency!='MANUAL' or demo)
            order by created_at desc,id limit 6 offset :offset""",
            u=uid,
            offset=page * 5,
        )
    return t.history(orders[:5]), kb.history(orders, page, demo())


async def cabinet(uid, action, allow_slot=False):
    sub = await core.sync(uid)
    if not sub:
        return t.NO_SUB, [kb.BUY, kb.BACK]
    if action == "sub":
        try:
            count = len(await core.devices(uid))
        except Problem:
            count = t.UNKNOWN
        if preview():
            sub["url"] = ""
        return t.subscription(sub, count), kb.subscription(sub)
    op, _, arg = action.partition(":")
    devices = await core.devices(uid)
    if op in ("unlink", "confirm"):
        device = next((d for d in devices if t.token(d["hwid"]) == arg), None)
        if not device:
            raise Problem(t.REMOVED)
        if op == "unlink":
            return t.unlink_text(
                device, t.device_label(devices, devices.index(device))
            ), [
                (t.CONFIRM_UNLINK, "confirm:" + arg),
                (t.BACK, "devices"),
            ]
        await core.unlink(uid, device["hwid"])
        devices = await core.devices(uid)
    start = int(arg) * 8 if op == "devices" and arg.isdecimal() and len(arg) < 6 else 0
    if start >= len(devices):
        start = 0
    limit = sub["devices"]
    can_buy = bool(t.active(sub) and limit and limit < 1000 and allow_slot)
    return t.device_list(devices, start, limit, can_buy), kb.devices(
        devices, start, limit, can_buy
    )


async def page(uid, action, msg):
    async with tx() as s:
        cfg = await settings(s)
        version = cfg["offer_version"]
        user = await one(
            s,
            """select u.blocked,u.devices,s.status,s.expires_at,s.devices as slots,
            exists(select 1 from consents where uid=:u and version=:v) as accepted
            from users u left join subscriptions s on s.uid=u.id where u.id=:u""",
            u=uid,
            v=version,
        )
        minimum = None
        if not demo() and not user["status"] and cfg["paused"] != "1":
            minimum = (
                await one(
                    s,
                    "select min(stars) as price from tariffs where enabled and stars>0",
                )
            )["price"]
    if action == "support":
        if t.link(cfg["support"]):
            return t.HELP_TEXT + t.HELP_CONTACT, [
                (t.WRITE_SUPPORT, cfg["support"]),
                kb.GUIDE,
                kb.BACK,
            ]
        return t.HELP_TEXT, [kb.GUIDE, kb.BACK]
    if user["blocked"]:
        return t.BLOCKED, [kb.HELP]
    if cfg["maintenance"] == "1" and uid not in admins:
        return t.maintenance(cfg["notice"]), [(t.REFRESH, "home"), kb.HELP]
    if demo() and uid not in admins:
        return t.CLOSED, []
    if not version or (not demo() and not t.link(cfg["offer_url"])):
        return t.NO_OFFER, [kb.HELP]
    if action == t.accept_key(version):
        await core.accept(uid, version)
    elif not user["accepted"]:
        accept = (t.ACCEPT, t.accept_key(version))
        if demo():
            return t.TRIAL_TERMS, [accept]
        return t.version_text(version), [
            (t.OFFER_LINK, cfg["offer_url"]),
            accept,
            kb.HELP,
        ]
    op, _, arg = action.partition(":")
    if op in ("sub", "devices", "unlink", "confirm"):
        allow = (
            cfg["paused"] != "1"
            and cfg["maintenance"] != "1"
            and (demo() or 0 < int(cfg["slot_stars"]) <= 10000)
        )
        return await cabinet(uid, action, allow)
    if op == "guide":
        if arg in t.PLATFORMS:
            sub = await core.sync(uid) if not preview() and t.active(user) else None
            url = sub.get("url") or "" if sub and t.active(sub) else ""
            return t.guide(arg, t.link(url) and len(url) <= 256), kb.guide(
                arg, cfg, url
            )
        return t.GUIDE_TEXT, kb.platforms(cfg)
    if op == "missing":
        return t.MISSING, [(t.BACK, "guide"), kb.HELP, kb.BACK]
    if op == "history" and arg.isdecimal() and len(arg) < 7:
        return await history(uid, int(arg))
    if op in ("buy", "order", "resume", "slot", "trial"):
        if cfg["paused"] == "1" or cfg["maintenance"] == "1":
            raise Problem(t.PAUSED)
        if op == "slot":
            price = int(cfg["slot_stars"])
            if not demo() and not price:
                raise Problem(t.NO_PRICE)
            label = t.TRIAL_BUTTON if demo() else f"{price} ⭐"
            return t.SLOT, [kb.purchase(0, label, demo()), (t.BACK, "devices")]
        if op == "buy":
            async with tx() as s:
                tariffs = await many(
                    s,
                    "select * from tariffs where :demo or (enabled and stars>0) order by id",
                    demo=demo(),
                )
            text = t.TRIAL_TARIFFS if demo() else t.TARIFFS
            return text if tariffs else t.NO_TARIFFS, kb.tariffs(
                tariffs, user, cfg, demo()
            )
        if demo() and op != "trial":
            raise Problem(t.DISABLED_PAY)
        if op == "resume":
            async with tx() as s:
                order = await one(
                    s,
                    """select * from orders where id=:i and uid=:u and currency='XTR'
                    and created_at > now()-interval '30 minutes'""",
                    i=arg,
                    u=uid,
                )
            if not order:
                raise Problem(t.STALE)
        else:
            months, _, nonce = arg.partition(":")
            if months not in ("0", "1", "3", "12") or len(nonce) != 24:
                raise Problem(t.RELOAD)
            if op == "trial":
                await core.checkout(uid, int(months), "DEMO", nonce)
                return t.NEW_ORDER, [kb.SUB, kb.BACK]
            order = await core.checkout(uid, int(months), "XTR", nonce)
        await invoice(msg, order)
        return None
    return t.home(uid, user, cfg, uid in admins, demo(), minimum)


async def acknowledge(event):
    with suppress(TelegramAPIError, TimeoutError):
        async with asyncio.timeout(3):
            await event.answer()


@dp.message()
@dp.callback_query()
async def handle(
    event: Message | CallbackQuery,
    webhook_reply: bool = False,
    acknowledged: bool = False,
):
    callback = isinstance(event, CallbackQuery)
    if callback and not acknowledged:
        await acknowledge(event)
    msg = event.message if callback else event
    if not isinstance(msg, Message) or msg.chat.type != "private":
        return
    uid = msg.chat.id
    if not callback and (msg.successful_payment or msg.refunded_payment):
        payment = msg.successful_payment or msg.refunded_payment
        ok = await payments.stars(
            uid,
            payment.invoice_payload,
            payment.currency,
            payment.total_amount,
            payment.telegram_payment_charge_id,
            refund=bool(msg.refunded_payment),
        )
        if not ok:
            async with tx() as s:
                await alert(
                    s,
                    "stars-mismatch:" + t.token(payment.telegram_payment_charge_id),
                    t.mismatch(uid),
                )
        return
    if (
        not event.from_user
        or event.from_user.id != uid
        or (preview() and uid not in admins)
    ):
        return
    command = (msg.text or "").partition(" ")[0].partition("@")[0]
    try:
        if await handle_admin(event):
            return
        await core.register(uid, event.from_user.username)
        action = (
            event.data or "home"
            if callback
            else ("support" if command in ("/support", "/paysupport") else "home")
        )
        result = await page(uid, action, msg)
        if result is None:
            return
        body, rows = result
    except Problem as exc:
        body, rows = t.failure(exc), [kb.HISTORY, kb.HELP, kb.BACK]
    except Exception as exc:  # noqa: BLE001 - avoid exposing service errors to users
        logger.warning("Cabinet error %s", type(exc).__name__)
        body, rows = t.ERROR, [kb.HELP, kb.BACK]
    if preview():
        body = body.replace(t.TRIAL, "") + "\n\n" + t.PREVIEW
    keyboard = kb.keyboard(rows)
    home = body.startswith("<b>" + t.HOME_TITLE + "</b>")
    if (
        webhook_reply
        and not callback
        and command == "/start"
        and not (home and env("HOME_BANNER_FILE_ID"))
    ):
        # Telegram executes this method directly from the webhook response.
        return dict(
            method="sendMessage",
            chat_id=uid,
            text=body,
            parse_mode="HTML",
            reply_markup=keyboard.model_dump(exclude_none=True, mode="json"),
            link_preview_options={"is_disabled": True},
        )
    await show(msg, body, keyboard, edit=callback, home=home)
