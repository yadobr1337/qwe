"""Private Telegram administration. No raw user replies or credentials in the audit log."""

import re
from html import escape
from secrets import token_hex
from urllib.parse import urlsplit
from uuid import UUID

from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from . import core, reports
from .config import admins, redis
from .db import Problem, many, notify, one, run, settings, tx
from .reports import MSK, integer, kopecks

LABELS = {
    "support": "Поддержка",
    "offer_url": "Оферта",
    "offer_version": "Версия оферты",
    "ios": "iOS",
    "android": "Android",
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
}
MENU = [
    ("📊 Статистика", "stats:all"),
    ("👥 Пользователи", "ask:find"),
    ("💳 Платежи", "payments:all:0"),
    ("📦 Тарифы", "tariffs"),
    ("🌐 Сквады", "squads:0"),
    ("📱 Устройства", "devices"),
    ("📢 Рассылка", "b:menu"),
    ("🔧 Технический режим", "maintenance"),
    ("⚙️ Настройки", "settings"),
    ("📋 Журнал действий", "log:0"),
    ("Личный кабинет", "home"),
]
PROMPTS = {
    "find": "Введите Telegram ID, @username или UUID Remnawave.",
    "filter": "Введите фильтр по образцу\n<code>id номер_заказа_или_платежа</code>\n<code>user 12345</code>\n<code>status paid</code> (pending, paid, canceled, refunded)\n<code>rub 299,99</code> или <code>xtr 100</code>\n<code>date 2026-12-01</code> (создание, МСК)",
    "period": "Укажите период включительно, например <code>2026-01-01,2026-02-28</code>.",
    "tariff": "Введите цену в ₽, цену в Stars, устройства и трафик в ГиБ (0 — без лимита). Например <code>299 200 5 0</code>.",
    "squad": "Введите вместимость и приоритет через пробел. Меньший приоритет выбирается первым.",
    "days": "На сколько дней изменить срок? Например 7 или -3.",
    "limit": "Введите индивидуальный лимит устройств от 1 до 1000.",
    "move": "Введите UUID целевого сквада из раздела «Сквады».",
    "note": "Введите персональное уведомление, до 2000 символов.",
    "grant": "Укажите срок ручной выдачи в месяцах (1, 3 или 12).",
}


def tariff(value):
    parts = value.split()
    if len(parts) != 4:
        raise Problem(PROMPTS["tariff"])
    rub, xtr, devices, traffic = parts
    return (
        kopecks(rub),
        integer(xtr, 1, 10000),
        integer(devices, 1, 1000),
        integer(traffic, 0, 8_000_000) * 1024**3,
    )


def setting(key, value):
    if key == "slot_stars":
        return str(integer(value, 0, 10000))
    if key == "devices":
        return str(integer(value, 0, 1000))
    if key == "notice" and 1 <= len(value) <= 1000:
        return value
    if key == "offer_version" and re.fullmatch(r"[a-zA-Z0-9._-]{1,32}", value):
        return value
    if key in LABELS and key != "offer_version" and len(value) <= 512:
        try:
            url = urlsplit(value)
            if (
                url.scheme == "https"
                and url.hostname
                and url.username is None
                and url.port != 0
                and not re.search(r'[\s\\<>\x00-\x1f"]', value)
            ):
                return value
        except ValueError:
            pass
    raise Problem("Некорректное значение настройки.")


async def audit(s, uid, action):
    await run(s, "insert into audit(uid,action) values(:u,:a)", u=uid, a=action)


async def save_setting(s, key, value):
    from .campaign import announce

    await run(s, "select pg_advisory_xact_lock(781125)")
    cfg = await settings(s)
    if cfg[key] == value:
        return
    if key == "offer_version" and await one(
        s, "select 1 from consents where version=:v limit 1", v=value
    ):
        raise Problem("Эта версия уже использовалась. Выберите новую.")
    await run(
        s,
        "insert into settings(key,value) values(:k,:v) on conflict(key) do update set value=excluded.value",
        k=key,
        v=value,
    )
    if key == "maintenance":
        await announce(
            s,
            "🔧 Начались технические работы.\n" + escape(cfg["notice"])
            if value == "1"
            else "✅ Технические работы завершены.",
        )
    if key == "offer_version":
        await announce(
            s,
            "Обновились условия обслуживания 1VPN. Ознакомьтесь с новой офертой в /start.",
        )


def timestamp(value):
    return value.astimezone(MSK).strftime("%d.%m.%Y %H:%M") if value else "—"


def pager(action, page, more):
    return ([("← Назад", f"{action}:{page - 1}")] if page else []) + (
        [("Далее →", f"{action}:{page + 1}")] if more else []
    )


class Panel:
    def __init__(self, event):
        self.callback = isinstance(event, CallbackQuery)
        self.msg = event.message if self.callback else event
        self.uid = event.from_user.id
        self.key = f"vpn:admin:{self.uid}"

    async def show(self, body, buttons=None, back="menu"):
        items = list(buttons or [])
        if back:
            items.append(("‹ Назад", back))

        def button(label, code):
            return InlineKeyboardButton(
                text=label,
                callback_data=code if code in ("b:menu", "home") else "a:" + code,
            )

        markup = InlineKeyboardMarkup(
            inline_keyboard=[[button(*item)] for item in items]
        )
        send = self.msg.edit_text if self.callback else self.msg.answer
        await send(body, reply_markup=markup, disable_web_page_preview=True)

    async def prompt(self, action):
        name, _, key = action.partition(":")
        if name == "set":
            text = {
                "notice": "Введите текст техработ, до 1000 символов.",
                "devices": "Введите лимит для новых заказов. 0 — по тарифу.",
                "slot_stars": "Цена ещё одного устройства в Stars до окончания подписки. 0 — отключить.",
                "offer_version": "Новая версия оферты (до 32 символов A–Z, a–z, 0–9, точка, дефис, подчёркивание). Все получат уведомление.",
            }.get(key, "Введите ссылку HTTPS.")
        else:
            text = PROMPTS[name]
        await self.show(text + "\n\nЖду ответ 5 минут. Для отмены — /admin.")
        await redis.set(self.key, action, ex=300)

    async def submit(self, action, value):
        name, _, key = action.partition(":")
        if name == "find":
            async with tx() as s:
                rows = await many(
                    s,
                    """select u.id from users u left join subscriptions r on u.id=r.uid
                    where cast(u.id as text)=:v or lower(u.username)=lower(:v) or r.remote=:v limit 10""",
                    v=value.removeprefix("@"),
                )
            if not rows:
                raise Problem("Пользователь не найден.")
            if len(rows) > 1:
                return await self.show(
                    "Уточните Telegram ID",
                    [(str(r["id"]), f"user:{r['id']}") for r in rows],
                )
            return await self.user(rows[0]["id"])
        if name == "period":
            reports.period(value)
            return await self.stats(value.replace(" ", ""))
        if name == "filter":
            reports.payment_filter(value)
            token = token_hex(6)
            await redis.set(f"{self.key}:filter:{token}", value, ex=900)
            return await self.orders(token, 0)
        if name in ("set", "tariff", "squad", "note"):
            async with tx() as s:
                if name == "set":
                    await save_setting(s, key, setting(key, value))
                elif name == "tariff":
                    price, stars, devices, traffic = tariff(value)
                    await run(
                        s,
                        "update tariffs set price=:p,stars=:x,devices=:d,traffic=:t where id=:i",
                        p=price,
                        x=stars,
                        d=devices,
                        t=traffic,
                        i=int(key),
                    )
                elif name == "squad":
                    cap, priority = value.split()
                    await run(
                        s,
                        "update squads set capacity=:c,priority=:p where id=:i",
                        c=integer(cap, 0),
                        p=integer(priority, 0),
                        i=key,
                    )
                else:
                    if not 0 < len(value) <= 2000:
                        raise Problem(PROMPTS["note"])
                    await notify(
                        s,
                        int(key),
                        f"personal:{self.uid}:{self.msg.message_id}",
                        escape(value),
                    )
                await audit(
                    s,
                    self.uid,
                    "Сохранено "
                    + action
                    + (" " + value if name in ("tariff", "squad") else ""),
                )
            if name == "note":
                return await self.show(
                    "Уведомление поставлено в очередь.", back=f"user:{key}"
                )
            if name == "tariff":
                return await self.tariffs()
            if name == "squad":
                return await self.squad(key)
            return await self.config(
                "maintenance"
                if key == "notice"
                else "devices"
                if key in ("devices", "slot_stars")
                else "settings"
            )
        target = int(key)
        if name == "grant":
            if value not in ("1", "3", "12"):
                raise Problem(PROMPTS["grant"])
            return await self.confirm(
                f"Выдать {value} мес. пользователю {target}?", f"grant:{target}:{value}"
            )
        if name == "move":
            change = {"squad": str(UUID(value))}
        elif name == "days":
            change = {"days": integer(value, -3650, 3650)}
        elif name == "limit":
            change = {"devices": integer(value, 1, 1000)}
        else:
            raise Problem("Повторите действие.")
        async with tx() as s:
            await audit(s, self.uid, f"Изменение {action} {value}")
        await core.modify(target, **change)
        return await self.user(target)

    async def confirm(self, text, action):
        nonce = token_hex(8)
        await redis.set(f"{self.key}:confirm:{nonce}", action, ex=180)
        await self.show(
            text,
            [("Подтвердить", f"confirm:{nonce}")],
            back=f"user:{action.split(':')[1]}",
        )

    async def user(self, target):
        async with tx() as s:
            u = await one(
                s,
                """select u.*,r.remote,r.status,r.expires_at,r.squad,r.devices as actual,r.traffic,r.synced_at
                from users u left join subscriptions r on r.uid=u.id where u.id=:i""",
                i=target,
            )
        if not u:
            raise Problem("Пользователь не найден.")
        body = (
            f"<b>Пользователь {target}</b> · {escape(u['username'] or '—')}\n"
            f"Регистрация {timestamp(u['created_at'])} МСК\n{'Заблокирован' if u['blocked'] else 'Доступ разрешён'}\n"
            f"Remnawave <code>{escape(u['remote'] or '—')}</code>\n{escape(u['status'] or 'Нет подписки')} · до {timestamp(u['expires_at'])}\n"
            f"Сквад <code>{escape(u['squad'] or '—')}</code>\nЛимит {u['actual'] or '—'} · индивидуальный {u['devices'] or '—'}\n"
            f"Трафик {(u['traffic'] or 0) / 1024**3:.2f} ГиБ · данные на {timestamp(u['synced_at'])}"
        )
        await self.show(
            body,
            [
                ("Синхронизировать", f"sync:{target}"),
                ("История покупок", f"payments:u{target}:0"),
                ("Выдать подписку", f"ask:grant:{target}"),
                ("Изменить срок", f"ask:days:{target}"),
                ("Лимит устройств", f"ask:limit:{target}"),
                ("Перенести", f"ask:move:{target}"),
                ("Уведомить", f"ask:note:{target}"),
                ("Разблокировать", f"unblock:{target}")
                if u["blocked"]
                else ("Заблокировать", f"block:{target}"),
            ],
        )

    async def stats(self, spec, export=False):
        async with tx() as s:
            rows = await reports.statistics(s, spec)
        if export:
            return await self.file(rows, "statistics")
        text = "<b>Статистика 1VPN</b>\n"
        for row in rows:
            line = f"{escape(row['Показатель'])} · {escape(str(row['Значение']))}\n"
            if len(text) + len(line) > 3700:
                text += "Остальные сквады — в CSV."
                break
            text += line
        await self.show(
            text,
            [
                (label, "stats:" + key)
                for key, label in (
                    ("1", "Сегодня"),
                    ("7", "7 дней"),
                    ("30", "30 дней"),
                    ("all", "Всё время"),
                )
            ]
            + [("Выбрать период", "ask:period"), ("Скачать CSV", "statcsv:" + spec)],
        )

    async def file(self, rows, name):
        await self.msg.answer_document(
            BufferedInputFile(reports.csv_data(rows), filename=name + ".csv"),
            protect_content=True,
        )

    async def orders(self, token, page, export=False):
        spec = "all"
        if token.startswith("u"):
            spec = "user " + token[1:]
        elif token != "all":
            spec = await redis.get(f"{self.key}:filter:{token}")
            if not spec:
                raise Problem("Фильтр устарел. Повторите поиск.")
        async with tx() as s:
            rows = await reports.payments(
                s, spec, 0 if export else page * 5, 50001 if export else 6
            )
        if export:
            if len(rows) > 50000:
                raise Problem("Более 50 000 заказов. Уточните фильтр для CSV.")
            return await self.file(rows, "orders")
        text = f"<b>Платежи · МСК</b>\nФильтр {escape(spec)}\n"
        for r in rows[:5]:
            text += (
                f"\n{timestamp(r['created_at'])} · {r['uid']} · {r['months']} мес.\n"
                f"<code>{escape(r['id'])}</code>\nПлатёж <code>{escape(r['payment'] or '—')}</code>\n"
                f"{r['amount']} {r['currency']} · возврат {r['refunded']} · {r['status']} / {r['delivery']}\n"
            )
        if not rows:
            text += "Нет заказов."
        await self.show(
            text,
            pager("payments:" + token, page, len(rows) > 5)
            + [("Поиск", "ask:filter"), ("Скачать CSV", "ordercsv:" + token)],
            back="user:" + token[1:] if token.startswith("u") else "menu",
        )

    async def tariffs(self):
        async with tx() as s:
            rows = await many(s, "select * from tariffs order by id")
        text = "<b>Тарифы</b> · 0 ГиБ — без лимита\n"
        buttons = []
        for r in rows:
            i = r["id"]
            text += f"\n{i} мес. · {r['price'] / 100:.2f} ₽ · {r['stars']} ⭐ · {r['devices']} устр. · {r['traffic'] / 1024**3:g} ГиБ"
            buttons.extend(
                [
                    (f"{i} мес. · изменить", f"ask:tariff:{i}"),
                    (
                        f"{i} мес. · " + ("отключить" if r["enabled"] else "включить"),
                        f"tariff:{i}:{int(not r['enabled'])}",
                    ),
                ]
            )
        await self.show(text, buttons)

    async def squad(self, key):
        async with tx() as s:
            q = next((r for r in await reports.squads(s) if r["id"] == key), None)
        if not q:
            raise Problem("Сквад не найден.")
        await self.show(
            f"<b>{escape(q['name'][:120])}</b> · приоритет {q['priority']}\n<code>{escape(key)}</code>\n{reports.occupancy(q)}\n"
            + ("" if q["present"] else "Нет в панели"),
            [
                ("Настроить", "ask:squad:" + key),
                (
                    "Исключить" if q["enabled"] else "Включить",
                    f"enable:{key}:{int(not q['enabled'])}",
                ),
            ],
            "squads:0",
        )

    async def config(self, section):
        async with tx() as s:
            cfg = await settings(s)
        if section == "maintenance":
            await self.show(
                f"<b>Техрежим</b> · {'включён' if cfg['maintenance'] == '1' else 'выключен'}\n{escape(cfg['notice'])}\nПри смене режима уведомим всех пользователей.",
                [
                    (
                        "Завершить техработы"
                        if cfg["maintenance"] == "1"
                        else "Начать техработы",
                        "switch:maintenance:" + str(1 - int(cfg["maintenance"])),
                    ),
                    (
                        "Возобновить покупки"
                        if cfg["paused"] == "1"
                        else "Приостановить покупки",
                        "switch:paused:" + str(1 - int(cfg["paused"])),
                    ),
                    ("Текст уведомления", "ask:set:notice"),
                ],
            )
        elif section == "devices":
            await self.show(
                f"<b>Устройства</b>\nЛимит для новых заказов · {cfg['devices']} (0 — по тарифу). Индивидуальный лимит имеет приоритет.",
                [
                    ("Изменить глобальный лимит", "ask:set:devices"),
                    (f"Доп. устройство · {cfg['slot_stars']} ⭐", "ask:set:slot_stars"),
                    ("Найти пользователя", "ask:find"),
                ],
            )
        else:
            await self.show(
                "<b>Настройки</b>\nПосле изменения условий обновите версию оферты.\n"
                + "\n".join(
                    f"{label} · {escape(cfg[key][:150] or '—')}"
                    for key, label in LABELS.items()
                ),
                [(label, "ask:set:" + key) for key, label in LABELS.items()],
            )

    async def dispatch(self, code):
        op, _, arg = code.partition(":")
        if op == "menu":
            return await self.show("<b>1VPN · Управление</b>", MENU, None)
        if op == "ask":
            return await self.prompt(arg)
        if op in ("stats", "statcsv"):
            return await self.stats(arg, op == "statcsv")
        if op == "payments":
            token, page = arg.split(":")
            return await self.orders(token, integer(page, 0))
        if op == "ordercsv":
            return await self.orders(arg, 0, True)
        if op in ("maintenance", "settings", "devices"):
            return await self.config(op)
        if op in ("tariff", "enable", "switch"):
            key, flag = arg.split(":")
            enabled = bool(integer(flag, 0, 1))
            async with tx() as s:
                if op == "tariff":
                    if not await one(
                        s,
                        "update tariffs set enabled=:b where id=:i and (not :b or price>0 and stars>0) returning id",
                        i=int(key),
                        b=enabled,
                    ):
                        raise Problem("Сначала укажите цены.")
                elif op == "enable":
                    if not await one(
                        s,
                        "update squads set enabled=:b where id=:i and (not :b or present and capacity>0) returning id",
                        i=key,
                        b=enabled,
                    ):
                        raise Problem("Проверьте наличие сквада и вместимость.")
                elif key in ("maintenance", "paused"):
                    await save_setting(s, key, flag)
                await audit(s, self.uid, "Применено " + code)
            if op == "enable":
                return await self.squad(key)
            if op == "switch":
                return await self.config("maintenance")
            return await self.tariffs()
        if op == "tariffs":
            return await self.tariffs()
        if op == "squad":
            return await self.squad(arg)
        if op in ("squads", "refresh"):
            if op == "refresh":
                await core.refresh_squads()
            page = integer(arg, 0)
            async with tx() as s:
                rows = await reports.squads(s)
            buttons = [
                (
                    ("🟢 " if q["enabled"] and q["present"] else "⚪ ")
                    + q["name"][:30]
                    + f" · {q['used']}/{q['capacity']}",
                    "squad:" + q["id"],
                )
                for q in rows[page * 8 : page * 8 + 8]
            ]
            await self.show(
                "<b>Внутренние сквады</b> · по приоритету",
                buttons
                + pager("squads", page, len(rows) > page * 8 + 8)
                + [("Обновить из Remnawave", "refresh:0")],
            )
            return
        if op == "log":
            page = integer(arg, 0)
            async with tx() as s:
                rows = await many(
                    s,
                    "select * from audit order by id desc limit 13 offset :n",
                    n=page * 12,
                )
            return await self.show(
                "<b>Журнал · МСК</b>\n"
                + "\n".join(
                    f"{timestamp(r['created_at'])} · {r['uid']} · {escape(r['action'][:140])}"
                    for r in rows[:12]
                ),
                pager("log", page, len(rows) > 12),
            )
        if op == "confirm":
            action = await redis.getdel(f"{self.key}:confirm:{arg}")
            if not action:
                raise Problem("Подтверждение истекло или уже использовано.")
            async with tx() as s:
                await audit(s, self.uid, "Подтверждено " + action)
            kind, target, *rest = action.split(":")
            if kind == "grant":
                await core.grant(int(target), int(rest[0]), f"admin:{self.uid}:{arg}")
            elif kind == "block":
                await core.modify(int(target), blocked=True)
            return await self.user(int(target))
        if op in ("user", "sync", "unblock", "block"):
            target = integer(arg, 1, 2**63 - 1)
            if op == "block":
                return await self.confirm(f"Заблокировать пользователя {target}?", code)
            if op == "sync":
                await core.sync(target)
            if op == "unblock":
                await core.modify(target, blocked=False)
            return await self.user(target)
        raise Problem("Откройте /admin заново.")


async def handle_admin(event: Message | CallbackQuery) -> bool:
    cb = isinstance(event, CallbackQuery)
    msg = event.message if cb else event
    data = (event.data or "") if cb else ""
    text = (msg.text or "").strip() if isinstance(msg, Message) and not cb else ""
    command = text.split("@", 1)[0] == "/admin"
    explicit = command or data.startswith(("a:", "b:"))
    if (
        not event.from_user
        or event.from_user.id not in admins
        or not isinstance(msg, Message)
        or msg.chat.type != "private"
        or msg.chat.id != event.from_user.id
    ):
        return explicit
    from .campaign import handle_campaign

    panel = Panel(event)
    if cb or text.startswith("/"):
        await redis.delete(panel.key)
    if await handle_campaign(event):
        return True
    if not explicit and (cb or not text or text.startswith("/")):
        return False
    action = None if explicit else await redis.getdel(panel.key)
    if not explicit and not action:
        return False
    code = "menu" if command else data[2:]
    try:
        async with tx() as s:
            await audit(s, panel.uid, "Ввод " + action if action else "Запрос " + code)
        if action:
            await panel.submit(action, text)
        else:
            await panel.dispatch(code)
    except Problem as exc:
        await panel.show(escape(str(exc)))
    except (ValueError, KeyError, OverflowError):
        await panel.show("Проверьте формат данных и повторите действие.")
    return True
