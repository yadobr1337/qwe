"""Private Telegram administration. No raw user replies or credentials in the audit log."""

import re
from html import escape
from secrets import token_hex
from urllib.parse import urlsplit
from uuid import UUID

from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    Message,
)

from . import core, reports, promo
from . import keyboards as kb
from . import templates as t
from .config import admins, redis
from .db import Problem, many, notify, one, run, settings, tx
from .keyboards import ADMIN_MENU as MENU
from .keyboards import pager
from .navigation import show
from .reports import integer, kopecks
from .templates import LABELS, PROMPTS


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
    raise Problem(t.INVALID_SETTING)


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
        raise Problem(t.USED_VERSION)
    await run(
        s,
        "insert into settings(key,value) values(:k,:v) on conflict(key) do update set value=excluded.value",
        k=key,
        v=value,
    )
    if key == "maintenance":
        await announce(
            s,
            t.maintenance(cfg["notice"]) if value == "1" else t.MAINTENANCE_END,
        )
    if key == "offer_version":
        await announce(
            s,
            t.OFFER_CHANGED,
        )


class Panel:
    def __init__(self, event):
        self.callback = isinstance(event, CallbackQuery)
        self.msg = event.message if self.callback else event
        self.uid = event.from_user.id
        self.key = f"vpn:admin:{self.uid}"

    async def show(self, body, buttons=None, back="menu"):
        markup = kb.admin(list(buttons or []), back)
        if buttons == MENU:
            from .portal_auth import admin_link

            link = await admin_link(self.uid)
            if link:
                markup.inline_keyboard.insert(0, [kb.web_admin(link)])
                body += "\n\nСсылка для входа действует 3 минуты. Не пересылайте её."
        await show(
            self.msg,
            body,
            markup,
            edit=self.callback,
            plain=True,
        )

    async def prompt(self, action):
        name, _, key = action.partition(":")
        if name == "set":
            text = t.SETTING_HINTS.get(key, t.SET_LINK)
        else:
            text = PROMPTS[name]
        await self.show(t.prompt(text))
        await redis.set(self.key, action, ex=300)

    async def submit(self, action, value):
        name, _, key = action.partition(":")
        if name == "promo":
            code, pct = value.split()
            async with tx() as s:
                name = await promo.manage(s, code, pct)
                await audit(s, self.uid, f"Промокод {name} · {pct}%")
            return await self.dispatch("promos:0")
        if name == "find":
            async with tx() as s:
                rows = await many(
                    s,
                    """select u.id from users u left join subscriptions r on u.id=r.uid
                    where cast(u.id as text)=:v or lower(u.username)=lower(:v) or r.remote=:v limit 10""",
                    v=value.removeprefix("@"),
                )
            if not rows:
                raise Problem(t.USER_MISSING)
            if len(rows) > 1:
                return await self.show(
                    t.FIND_TEXT,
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
                return await self.show(t.NOTE_SENT, back=f"user:{key}")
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
            if value not in ("1", "3", "6", "12"):
                raise Problem(PROMPTS["grant"])
            return await self.confirm(
                t.grant_question(target, value), f"grant:{target}:{value}"
            )
        if name == "move":
            change = {"squad": str(UUID(value))}
        elif name == "days":
            change = {"days": integer(value, -3650, 3650)}
        elif name == "limit":
            change = {"devices": integer(value, 1, 1000)}
        else:
            raise Problem(t.RETRY)
        async with tx() as s:
            await audit(s, self.uid, f"Изменение {action} {value}")
        await core.modify(target, **change)
        return await self.user(target)

    async def confirm(self, text, action):
        nonce = token_hex(8)
        await redis.set(f"{self.key}:confirm:{nonce}", action, ex=180)
        await self.show(
            t.confirm_text(text),
            [
                (
                    t.BLOCK if action.startswith("block:") else t.CONFIRM,
                    f"confirm:{nonce}",
                )
            ],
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
            raise Problem(t.USER_MISSING)
        await self.show(t.user_card(u), kb.user_actions(target, u["blocked"]))

    async def stats(self, spec, export=False):
        async with tx() as s:
            rows = await reports.statistics(s, spec)
        if export:
            return await self.file(rows, "statistics")
        await self.show(t.report_text(rows), kb.stats(spec))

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
                raise Problem(t.FILTER_EXPIRED)
        async with tx() as s:
            rows = await reports.payments(
                s, spec, 0 if export else page * 5, 50001 if export else 6
            )
        if export:
            if len(rows) > 50000:
                raise Problem(t.CSV_TOO_LARGE)
            return await self.file(rows, "orders")
        await self.show(
            t.payment_list(spec, rows[:5]),
            pager("payments:" + token, page, len(rows) > 5)
            + [(t.SEARCH, "ask:filter"), (t.CSV, "ordercsv:" + token)],
            back="user:" + token[1:] if token.startswith("u") else "menu",
        )

    async def tariffs(self):
        async with tx() as s:
            rows = await many(s, "select * from tariffs order by id")
        await self.show(t.tariff_list(rows), kb.admin_tariffs(rows))

    async def squad(self, key):
        async with tx() as s:
            q = next((r for r in await reports.squads(s) if r["id"] == key), None)
        if not q:
            raise Problem(t.NO_SQUAD)
        await self.show(
            t.squad_card(q, reports.occupancy(q)),
            [
                (t.CONFIGURE, "ask:squad:" + key),
                (
                    t.EXCLUDE if q["enabled"] else t.ENABLE,
                    f"enable:{key}:{int(not q['enabled'])}",
                ),
            ],
            "squads:0",
        )

    async def config(self, section):
        async with tx() as s:
            cfg = await settings(s)
        await self.show(t.config_text(section, cfg), kb.config(section, cfg))

    async def dispatch(self, code):
        op, _, arg = code.partition(":")
        if op == "menu":
            async with tx() as s:
                rows = await reports.statistics(s, "1")
            return await self.show(t.dashboard(rows), MENU, None)
        if op == "legal":
            from . import legal

            kind, raw = arg.split(":")
            start = integer(raw, 0)
            async with tx() as s:
                text = (await legal.drafts(s))[kind]
            buttons = []
            if start:
                buttons.append(("‹ Назад", f"legal:{kind}:{max(0, start - 700)}"))
            if start + 700 < len(text):
                buttons.append(("Далее ›", f"legal:{kind}:{start + 700}"))
            return await self.show(
                "<b>Черновик · "
                + legal.TITLES[kind]
                + "</b>\n\n"
                + escape(text[start : start + 700]),
                buttons,
                "settings",
            )
        if op in ("promos", "togglepromo"):
            async with tx() as s:
                start = 0
                if op == "togglepromo":
                    code, flag = arg.split(":")
                    await promo.manage(s, code, enabled=bool(integer(flag, 0, 1)))
                else:
                    start = integer(arg, 0)
                rows = await promo.listing(s, 9, start)
            return await self.show(
                t.promo_admin(rows[:8]), kb.promos(rows, start), "tariffs"
            )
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
                        raise Problem(t.SET_PRICES)
                elif op == "enable":
                    if not await one(
                        s,
                        "update squads set enabled=:b where id=:i and (not :b or present and capacity>0) returning id",
                        i=key,
                        b=enabled,
                    ):
                        raise Problem(t.CHECK_SQUAD)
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
                (t.squad_label(q), "squad:" + q["id"])
                for q in rows[page * 8 : page * 8 + 8]
            ]
            return await self.show(
                t.SQUADS,
                buttons
                + pager("squads", page, len(rows) > page * 8 + 8)
                + [(t.REFRESH_SQUADS, "refresh:0")],
            )
        if op == "log":
            page = integer(arg, 0)
            async with tx() as s:
                rows = await many(
                    s,
                    "select * from audit order by id desc limit 13 offset :n",
                    n=page * 12,
                )
            return await self.show(
                t.log_text(rows[:12]), pager("log", page, len(rows) > 12)
            )
        if op == "confirm":
            action = await redis.getdel(f"{self.key}:confirm:{arg}")
            if not action:
                raise Problem(t.CONFIRM_EXPIRED)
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
                return await self.confirm(t.block_question(target), code)
            if op == "sync":
                await core.sync(target)
            if op == "unblock":
                await core.modify(target, blocked=False)
            return await self.user(target)
        raise Problem(t.OPEN_ADMIN)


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
    from .dashboard import can_manage

    if not await can_manage(event.from_user.id):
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
        await panel.show(t.failure(exc))
    except (ValueError, KeyError, OverflowError):
        await panel.show(t.BAD_FORMAT)
    return True
