"""Telegram private cabinet. Payment updates bypass interactive access gates."""

import asyncio
import logging
from contextlib import suppress
from html import escape
from secrets import token_hex

from aiogram import Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from . import core, payments
from . import templates as t
from .admin import handle_admin
from .config import admins, demo, preview
from .db import Problem, alert, many, one, settings, tx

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
        raise Problem("Платежи отключены.")
    if order["status"] != "pending":
        raise Problem("Заказ уже закрыт. Проверьте историю покупок.")
    period = t.PERIODS[order["months"]]
    usage = t.data_size(order["traffic"]) if order["traffic"] else "без ограничений"
    await msg.answer_invoice(
        title=f"1VPN · {period}",
        description=f"Устройств: {order['devices']}. Трафик: {usage}. Разовый платёж.",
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
    body = "<b>1VPN · История покупок</b>\n\n" + (
        "\n\n".join(map(t.order, orders[:5])) or "Покупок пока нет."
    )
    rows = [
        ("Открыть счёт ⭐", "resume:" + o["id"])
        for o in orders[:5]
        if not demo() and o["status"] == "pending" and o["currency"] == "XTR"
    ]
    if page:
        rows.append(("‹ Новее", f"history:{page - 1}"))
    if len(orders) > 5:
        rows.append(("Ранее ›", f"history:{page + 1}"))
    return body, rows + [t.BACK]


async def cabinet(uid, action):
    sub = await core.sync(uid)
    if not sub:
        return t.NO_SUB, [t.MENU[0], t.BACK]
    if action == "sub":
        try:
            count = len(await core.devices(uid))
        except Problem as exc:
            logger.warning("Device list unavailable %s", type(exc).__name__)
            count = "нет данных"
        rows = [
            ("Продлить", "buy"),
            t.MENU[2],
            t.MENU[3],
            ("Обновить информацию", "sub"),
            t.BACK,
        ]
        if preview():
            sub["url"] = ""
        if sub["status"] == "ACTIVE" and t.link(sub.get("url") or ""):
            rows.insert(0, ("Подключиться", sub["url"]))
            if len(sub["url"]) <= 256:
                rows.insert(1, ("Скопировать ссылку", sub["url"]))
        return t.subscription(sub, count), rows

    op, _, arg = action.partition(":")
    devices = await core.devices(uid)
    if op in ("unlink", "confirm"):
        device = next((d for d in devices if t.token(d["hwid"]) == arg), None)
        if not device:
            raise Problem("Устройство уже отвязано.")
        if op == "unlink":
            return f"Отвязать {t.device(device)}?", [
                ("Да, отвязать", "confirm:" + arg),
                ("‹ Назад", "devices"),
            ]
        await core.unlink(uid, device["hwid"])
        devices = await core.devices(uid)
    start = int(arg) * 8 if op == "devices" and arg.isdecimal() and len(arg) < 6 else 0
    body = (
        f"<b>1VPN · Мои устройства</b>\n\nЗарегистрировано: {len(devices)} из {sub['devices'] or '∞'}."
        "\nВ список входят и отключённые от сети устройства."
    )
    rows = []
    for i, device in enumerate(devices[start : start + 8], start + 1):
        body += f"\n\n{i}. {t.device(device)}"
        rows.append((f"Отвязать №{i}", "unlink:" + t.token(device["hwid"])))
    if start:
        rows.append(("‹ Назад", f"devices:{start // 8 - 1}"))
    if len(devices) > start + 8:
        rows.append(("Далее ›", f"devices:{start // 8 + 1}"))
    if sub["status"] == "ACTIVE" and sub["devices"]:
        rows.append(("Добавить устройство", "slot"))
    return body, rows + [("‹ Моя подписка", "sub"), t.BACK]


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
    if action == "support":
        if t.link(cfg["support"]):
            return t.SUPPORT_TEXT, [("Написать в поддержку", cfg["support"]), t.BACK]
        return "Контакт поддержки пока не указан.", [t.BACK]
    if user["blocked"]:
        return "Доступ ограничен.", [t.SUPPORT]
    if cfg["maintenance"] == "1" and uid not in admins:
        return escape(cfg["notice"]), [("Обновить", "home"), t.SUPPORT]
    if demo() and uid not in admins:
        return "1VPN · Закрытое тестирование. Продажи пока не открыты.", []
    if not version or (not demo() and not t.link(cfg["offer_url"])):
        return "Публичная оферта временно недоступна.", [t.SUPPORT]
    if action == t.accept_key(version):
        await core.accept(uid, version)
    elif not user["accepted"]:
        if demo():
            return t.TRIAL_TERMS, [("Принимаю условия", t.accept_key(version))]
        return t.OFFER + f"\nВерсия {escape(version)}", [
            ("Публичная оферта", cfg["offer_url"]),
            ("Принимаю условия", t.accept_key(version)),
            t.SUPPORT,
        ]
    op, _, arg = action.partition(":")
    if op in ("sub", "devices", "unlink", "confirm"):
        return await cabinet(uid, action)
    if op == "guide":
        rows = [
            (p, cfg[p.lower()] if t.link(cfg[p.lower()]) else "missing")
            for p in t.PLATFORMS
        ]
        return t.GUIDE, rows + [("‹ Моя подписка", "sub"), t.BACK]
    if op == "missing":
        return "Инструкция для этой платформы пока недоступна.", [
            ("‹ Назад", "guide"),
            t.SUPPORT,
        ]
    if op == "history" and arg.isdecimal() and len(arg) < 7:
        return await history(uid, int(arg))
    if op in ("buy", "order", "resume", "slot", "trial"):
        if cfg["paused"] == "1" or cfg["maintenance"] == "1":
            raise Problem("Покупки временно приостановлены.")
        if op == "slot":
            price = int(cfg["slot_stars"])
            if not demo() and not price:
                raise Problem("Цена дополнительного устройства пока не задана.")
            label = "Тест без списания" if demo() else f"{price} ⭐"
            return (
                "Плюс одно устройство до окончания текущей подписки. Срок не изменится.",
                [
                    (label, ("trial" if demo() else "order") + ":0:" + token_hex(12)),
                    ("‹ Назад", "devices"),
                ],
            )
        if op == "buy":
            async with tx() as s:
                tariffs = await many(
                    s,
                    "select * from tariffs where :demo or (enabled and stars>0) order by id",
                    demo=demo(),
                )
            rows = []
            for tariff in tariffs:
                months = tariff["id"]
                limit = user["devices"] or int(cfg["devices"]) or tariff["devices"]
                traffic = t.data_size(tariff["traffic"]) if tariff["traffic"] else "∞"
                if demo():
                    rows.append(
                        (
                            f"{t.PERIODS[months]} · {limit} устр. · Тест",
                            f"trial:{months}:{token_hex(12)}",
                        )
                    )
                    continue
                rows.append(
                    (
                        f"{t.PERIODS[months]} · {limit} устр. · {traffic} · {tariff['stars']} ⭐",
                        f"order:{months}:{token_hex(12)}",
                    )
                )
            if demo():
                return (
                    "<b>1VPN · Тест без списаний</b>\n\nВыберите срок. "
                    + (
                        "Проверяем выдачу без подключения к сети."
                        if preview()
                        else "Бот выдаст реальный доступ без оплаты."
                    ),
                    rows + [t.BACK],
                )
            return (
                "<b>1VPN · Выберите тариф</b>\n\nРазовая оплата в Telegram Stars."
                if rows
                else "Нет доступных тарифов."
            ), rows + [t.BACK]
        if demo() and op != "trial":
            raise Problem("Платежи отключены.")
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
                raise Problem("Счёт устарел. Обновите историю покупок.")
        else:
            months, _, nonce = arg.partition(":")
            if months not in ("0", "1", "3", "12") or len(nonce) != 24:
                raise Problem("Обновите список тарифов.")
            if op == "trial":
                await core.checkout(uid, int(months), "DEMO", nonce)
                return (
                    "Тестовый заказ принят. Списаний нет. Подтверждение придёт после выдачи.",
                    [("Моя подписка", "sub"), t.BACK],
                )
            order = await core.checkout(uid, int(months), "XTR", nonce)
        await invoice(msg, order)
        return None
    return t.home(uid, user, cfg, uid in admins, demo())


@dp.message()
@dp.callback_query()
async def handle(event: Message | CallbackQuery, webhook_reply: bool = False):
    callback = isinstance(event, CallbackQuery)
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
                    f"Проверьте платёж Stars пользователя {uid}. Данные не совпали с заказом.",
                )
        return
    if (
        not event.from_user
        or event.from_user.id != uid
        or (preview() and uid not in admins)
    ):
        return
    command = (msg.text or "").partition(" ")[0].partition("@")[0]
    if callback:
        with suppress(TelegramBadRequest):
            await event.answer()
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
        body, rows = escape(str(exc)), [t.MENU[4], t.SUPPORT, t.BACK]
    except Exception as exc:  # noqa: BLE001 - avoid exposing service errors to users
        logger.warning("Cabinet error %s", type(exc).__name__)
        body, rows = t.ERROR, [t.SUPPORT, t.BACK]
    show = msg.edit_text if callback else msg.answer
    if preview():
        body = "🧪 <b>Тест · VPN имитируется, списаний нет</b>\n\n" + body
    keyboard = t.keyboard(rows)
    if webhook_reply and not callback and command == "/start":
        # Telegram executes this method directly from the webhook response.
        return dict(
            method="sendMessage",
            chat_id=uid,
            text=body,
            parse_mode="HTML",
            reply_markup=keyboard.model_dump(exclude_none=True, mode="json"),
            link_preview_options={"is_disabled": True},
        )
    await show(body, reply_markup=keyboard, disable_web_page_preview=True)
