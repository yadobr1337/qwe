"""Telegram private cabinet. Payment updates bypass interactive access gates."""

import asyncio
import logging
from contextlib import suppress

from aiogram import Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from . import core, payments, banners, promo, yoo
from . import keyboards as kb
from . import templates as t
from .admin import handle_admin
from .config import admins, demo, env, preview, redis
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
    period = t.term(order)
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
    result = await _page(uid, action, msg)
    if (
        result
        and not demo()
        and env("REQUIRE_SALES_DOCUMENTS") == "1"
        and any(v in ("buy", "slot") for _, v in result[1])
    ):
        async with tx() as s:
            cfg = await settings(s)
            shop = await yoo.shop_url(s, cfg)
            stars = not cfg.get("sales_locked") and await one(
                s,
                "select 1 from tariffs where enabled and not archived and stars>0 limit 1",
            )
        rows = []
        for label, value in result[1]:
            if value == "buy" and shop:
                rows.append((t.SHOP_PAY, "mini:plans"))
            if stars or value not in ("buy", "slot"):
                rows.append((label, value))
        return result[0], rows
    if not result or not demo() or uid in admins:
        return result
    body, rows = result
    rows = [row for row in rows if row[1] not in ("buy", "slot")]
    rows.sort(key=lambda row: row[1] != "free")
    return body, rows


async def _page(uid, action, msg):
    async with tx() as s:
        cfg = await settings(s, uid)
        version = cfg["offer_version"]
        user = await one(
            s,
            """select u.blocked,u.trial_used_at,u.devices,s.trial,s.status,s.expires_at,s.devices as slots,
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
                    "select min(stars) as price from tariffs where enabled and not archived and stars>0",
                )
            )["price"]
    privacy = (
        [("Обработка данных", cfg["privacy_url"])]
        if t.link(cfg.get("privacy_url", ""))
        else []
    )
    test_links = (
        [("Условия тестирования", cfg["test_url"])]
        if t.link(cfg.get("test_url", ""))
        else []
    )
    eligible = (
        not user["trial_used_at"]
        and not t.active(user)
        and cfg["trial_enabled"] == "1"
        and cfg["paused"] != "1"
    )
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
    public_test = demo() and uid not in admins
    hint = (t.TRIAL_HINT if eligible else t.NO_TRIAL) if public_test else None
    if (
        not demo()
        and (cfg.get("sales_locked") or not minimum)
        and env("REQUIRE_SALES_DOCUMENTS") == "1"
    ):
        hint = t.TRIAL_HINT if eligible else "Управляйте доступом в личном кабинете."
    offer_label = (
        "Условия бесплатного доступа" if cfg.get("sales_locked") else t.OFFER_LINK
    )
    if not version or (not demo() and not t.link(cfg["offer_url"])):
        return t.NO_OFFER, [*privacy, kb.HELP]
    if action == t.accept_key(version):
        await core.accept(uid, version)
    elif not user["accepted"]:
        accept = (t.ACCEPT, t.accept_key(version))
        if demo():
            return t.WELCOME + (t.OPEN_TERMS if public_test else t.TRIAL_TERMS), [
                accept,
                *test_links,
                *privacy,
                kb.HELP,
            ]
        if cfg.get("sales_locked"):
            return (
                t.WELCOME
                + "Доступ к кабинету и пробный период бесплатны. Прочитайте условия и информацию об обработке данных перед подключением.",
                [(offer_label, cfg["offer_url"]), *privacy, accept, kb.HELP],
            )
        return t.WELCOME + t.version_text(version), [
            (t.OFFER_LINK, cfg["offer_url"]),
            accept,
            *privacy,
            kb.HELP,
        ]
    op, _, arg = action.partition(":")
    if op in ("promo", "applypromo", "clearpromo"):
        if op == "promo":
            async with tx() as s:
                offer = await promo.selected(s, uid)
        else:
            if op == "applypromo" and not arg.strip():
                raise Problem("Введите промокод.")
            if op == "applypromo":
                key = f"promo:rate:{uid}"
                if await redis.incr(key) > 10:
                    raise Problem("Слишком много попыток. Попробуйте через минуту.")
                await redis.expire(key, 60)
            offer = await promo.apply(uid, arg if op == "applypromo" else "")
        await redis.set(f"promo:input:{uid}", "1", ex=300)
        return t.promo_text(offer), [
            kb.BUY,
            *([("Убрать промокод", "clearpromo")] if offer else []),
            kb.BACK,
        ]
    if op == "account":
        return t.home_text(
            user, demo(), minimum, hint
        ) + f"\n\nTelegram ID · <code>{uid}</code>", [
            kb.SUB,
            kb.HISTORY,
            (t.PROMO, "promo"),
            *test_links,
            *privacy,
            *([(offer_label, cfg["offer_url"])] if t.link(cfg["offer_url"]) else []),
            kb.BACK,
        ]
    if op == "qr" and not preview():
        sub = await core.sync(uid)
        if not sub or not t.active(sub) or not t.link(sub.get("url", "")):
            raise Problem(t.STALE)
        await show(
            msg,
            t.QR_PRIVATE,
            kb.keyboard([(t.BACK, "sub"), kb.BACK]),
            edit=True,
            qr=banners.private_qr(sub["url"]),
        )
        return
    if op in ("free", "activate"):
        if not eligible:
            raise Problem(t.STALE)
        if op == "free":
            return t.trial_info(int(cfg["trial_hours"])), [
                ("Активировать бесплатно", "activate"),
                kb.BACK,
            ]
        await core.trial(uid)
        return await cabinet(uid, "sub")
    if op in ("sub", "devices", "unlink", "confirm"):
        allow = (
            cfg["paused"] != "1"
            and cfg["maintenance"] != "1"
            and (demo() or 0 < int(cfg["slot_stars"]) <= 10000)
        )
        body, rows = await cabinet(
            uid, action, allow and not public_test and not user["trial"]
        )
        if eligible and body == t.NO_SUB:
            rows.insert(0, (t.trial_label(int(cfg["trial_hours"])), "free"))
        if public_test and body == t.NO_SUB:
            body = t.EMPTY_SUB + hint
        return body, rows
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
    if op in ("buy", "calc", "order", "resume", "slot", "trial"):
        if public_test or cfg.get("sales_locked"):
            return t.NO_SALES, [kb.HELP, kb.BACK]
        if cfg["paused"] == "1" or cfg["maintenance"] == "1":
            raise Problem(t.PAUSED)
        if not demo() and op in ("calc", "slot"):
            return await review(uid, "0:0" if op == "slot" else arg, user, cfg)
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
                    "select * from tariffs where not archived and (:demo or (enabled and stars>0)) order by id",
                    demo=demo(),
                )
                offer = await promo.selected(s, uid)
            if offer and not demo():
                for tariff in tariffs:
                    tariff["stars"] = promo.price(tariff["stars"], offer)
            text = t.TRIAL_TARIFFS if demo() else t.TARIFFS
            if t.active(user):
                text = text.replace("<b>Тарифы</b>", "<b>Продление подписки</b>")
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
            months, _, rest = arg.partition(":")
            nonce, *terms = rest.split(":")
            if not months.isdecimal() or len(months) > 9 or len(nonce) != 24:
                raise Problem(t.RELOAD)
            if op == "trial":
                await core.checkout(uid, int(months), "DEMO", nonce)
                return t.NEW_ORDER, [kb.SUB, kb.BACK]
            if not terms:
                return await review(uid, months + ":0", user, cfg)
            if len(terms) != 2 or not all(n.isdecimal() and len(n) <= 5 for n in terms):
                raise Problem(t.STALE)
            order = await core.checkout(
                uid,
                int(months),
                "XTR",
                nonce,
                devices=int(terms[0]),
                expected_amount=int(terms[1]),
            )
        await invoice(msg, order)
        return None
    if op == "accept" and action != t.accept_key(version):
        raise Problem(t.STALE)
    if op not in ("accept", "home"):
        raise Problem(t.STALE)
    return t.home_text(user, demo(), minimum, hint).replace(
        "Личный кабинет", "Добро пожаловать в 1VPN", 1
    ), kb.menu(user, cfg, uid in admins, eligible)


async def review(uid, arg, user, cfg):
    plan, _, raw = arg.partition(":")
    if not plan.isdecimal() or len(plan) > 9 or not raw.isdecimal() or len(raw) > 4:
        raise Problem(t.STALE)
    pid = int(plan)
    current = (user["slots"] or 0) if t.active(user) else 0
    unit = int(cfg["slot_stars"])
    async with tx() as s:
        if pid:
            item = await one(s, "select * from tariffs where id=:p", p=pid)
            if not item:
                raise Problem(t.STALE)
            low = max(item["devices"], current)
            high = item["max_devices"] if unit else item["devices"]
            count = int(raw) or max(low, user["devices"] or int(cfg["devices"]))
            q = core.quote(item, "XTR", count, cfg)
            offer = await promo.selected(s, uid)
            total, base, extra = q["amount"], q["base_amount"], q["extra_devices"]
        else:
            if not current or not unit or user["trial"]:
                raise Problem(t.NO_PRICE)
            previous = await one(
                s,
                "select t.max_devices from orders o join tariffs t on t.id=o.months where o.uid=:u and o.delivery='done' and o.months>0 order by o.activated_at desc limit 1",
                u=uid,
            )
            item = None
            offer = None
            low = current + 1
            high = previous["max_devices"] if previous else 1000
            count = int(raw) or low
            extra = count - current
            total, base = extra * unit, 0
    if not low <= count <= high or not 1 <= total <= 10000:
        raise Problem(t.RELOAD)
    return t.price_review(
        item, count, base, extra, total, user["expires_at"], offer
    ), kb.review(pid, count, low, high, promo.price(total, offer))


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
    action = "home"
    try:
        if await handle_admin(event):
            return
        await core.register(uid, event.from_user.username)
        if not callback and (
            command == "/login" or msg.text in ("/start login", "/start admin_web")
        ):
            if env("ADMIN_ONLY") == "1" or msg.text == "/start admin_web":
                from .portal_auth import admin_link

                link = await admin_link(uid)
                if link:
                    from aiogram.types import InlineKeyboardMarkup

                    await msg.answer(
                        "<b>Веб-админка</b>\n\nСсылка действует 3 минуты. Не пересылайте её. После перехода введите код из приложения-аутентификатора.",
                        reply_markup=InlineKeyboardMarkup(
                            inline_keyboard=[[kb.web_admin(link)]]
                        ),
                        protect_content=True,
                    )
                else:
                    await msg.answer(
                        "Веб-кабинет временно отключён. Управляйте подпиской через /start."
                    )
                return
            from .portal_auth import login_code

            body = await login_code(uid, event.from_user.first_name)
            if body:
                await msg.answer(
                    body, protect_content=True, disable_web_page_preview=True
                )
                return
        action = (
            event.data or "home"
            if callback
            else ("support" if command in ("/support", "/paysupport") else "home")
        )
        if not callback and command == "/start" and not demo():
            payload = (msg.text or "").partition(" ")[2]
            if payload == "mini_slot":
                action = "slot"
            elif (
                payload.startswith("mini_plan_")
                and payload[10:].isdecimal()
                and len(payload) <= 19
            ):
                action = "calc:" + payload[10:] + ":0"
        key = f"promo:input:{uid}"
        if not callback and command in ("/privacy", "/terms"):
            if demo():
                from . import legal

                body = (
                    legal.NOTICE
                    if command == "/privacy"
                    else legal.SERVICE + "\n\n" + legal.TEST
                )
                return await show(
                    msg,
                    "<b>"
                    + (
                        "Обработка данных"
                        if command == "/privacy"
                        else "Условия тестирования"
                    )
                    + "</b>\n\n"
                    + body,
                    kb.keyboard([kb.BACK]),
                    edit=False,
                    plain=True,
                )
            action = "account"
        elif not callback and command == "/promo":
            raw = (msg.text or "").partition(" ")[2].strip()
            action = "applypromo:" + raw if raw else "promo"
        elif (
            not callback
            and msg.text
            and not command.startswith("/")
            and await redis.get(key)
        ):
            action = "applypromo:" + msg.text.strip()
        elif action not in ("promo", "clearpromo"):
            await redis.delete(key)
        result = await page(uid, action, msg)
        if result is None:
            return
        body, rows = result
    except Problem as exc:
        if str(exc) == t.WAIT:
            return await show(
                msg, t.WAIT, kb.keyboard([(t.CHECK, action)]), edit=callback, plain=True
            )
        body, rows = (
            t.failure(exc),
            (
                [(t.PROMO, "promo"), kb.BACK]
                if action.startswith("applypromo:")
                else [kb.HISTORY, kb.HELP, kb.BACK]
            ),
        )
    except Exception as exc:  # noqa: BLE001 - avoid exposing service errors to users
        logger.warning("Cabinet error %s", type(exc).__name__)
        body, rows = t.ERROR, [kb.HELP, kb.BACK]
    if preview():
        body = body.replace(t.TRIAL, "") + "\n\n" + t.PREVIEW
    if any(k == t.BACK for k, v in rows) and kb.BACK not in rows:
        rows.append(kb.BACK)
    keyboard = kb.keyboard(rows)
    home = body.startswith("<b>Добро пожаловать в 1VPN</b>") and not body.startswith(
        (t.WELCOME + t.TRIAL_TERMS, t.WELCOME + t.OPEN_TERMS, t.WELCOME + t.OFFER)
    )
    if (
        webhook_reply
        and not callback
        and command == "/start"
        and env("BOT_BANNERS", "1") != "1"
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
    await show(
        msg,
        body,
        keyboard,
        edit=callback,
        home=home,
        scene="main" if home else banners.scene(action, body),
    )
