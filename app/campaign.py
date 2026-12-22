"""PostgreSQL outbox. An ambiguous Telegram result is never auto-replayed."""

import json
from uuid import uuid4

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import CallbackQuery, ForceReply

from . import keyboards as kb
from . import templates as t
from .config import admins, bot, redis, env
from .db import Problem, many, one, run, tx
from .navigation import show
from .templates import AUDIENCES
from .templates import CAMPAIGN_LABELS as LABELS

BACK = (t.BACK, "b:menu")


async def announce(s, body):
    await run(
        s,
        """insert into notifications(key,uid,body)
        select :prefix || cast(id as text), id, :body from users where not unreachable""",
        prefix=f"notice:{uuid4()}:",
        body=body,
    )


async def start(s, uid, bid):
    row = await one(
        s,
        """update broadcasts set status='running'
        where uid=:u and id=:b and status='draft' returning audience,body""",
        u=uid,
        b=bid,
    )
    if not row:
        return
    await run(
        s,
        """insert into notifications(key,uid,body,broadcast)
        select :prefix || cast(u.id as text),u.id,:body,:bid
        from users u left join subscriptions v on v.uid=u.id
        where not u.unreachable and (
            :a='all' or (:a='active' and v.status='ACTIVE' and v.expires_at>now())
            or (:a='trial' and v.trial and v.status='ACTIVE' and v.expires_at>now() and not u.blocked)
            or (:a='expired' and v.expires_at<=now())
            or (:a='none' and not exists(select 1 from orders o where o.uid=u.id
                and o.currency!='MANUAL' and o.paid_at is not null))
            or :a='squad:' || v.squad)
        on conflict do nothing""",
        prefix=f"campaign:{bid}:",
        bid=bid,
        a=row["audience"],
        body=row["body"],
    )


async def cancel(s, uid, bid):
    await run(
        s,
        """update broadcasts set status='canceled'
        where id=:b and uid=:u and status in ('draft','running')""",
        u=uid,
        b=bid,
    )
    await run(
        s,
        """update notifications set status='canceled'
        where broadcast=:b and status='queued' and exists(
          select 1 from broadcasts where id=:b and uid=:u and status='canceled')""",
        u=uid,
        b=bid,
    )


async def send(uid, body, kind, media, buttons):
    markup = kb.keyboard(buttons, broadcast=True) if buttons else None
    if kind == "photo":
        return await bot.send_photo(uid, media, caption=body, reply_markup=markup)
    if kind == "video":
        return await bot.send_video(uid, media, caption=body, reply_markup=markup)
    return await bot.send_message(
        uid, body, reply_markup=markup, disable_web_page_preview=True
    )


async def deliver():
    # Commit the claim before calling Telegram. A crash must not duplicate a message.
    async with tx() as s:
        row = await one(
            s,
            """select n.*,b.kind,b.media,b.buttons,u.unreachable
            from notifications n left join broadcasts b on b.id=n.broadcast
            left join users u on u.id=n.uid
            where n.status='queued' and (n.broadcast is null or b.status='running')
            order by (n.broadcast is not null),n.created_at,n.key limit 1 for update of n skip locked""",
        )
        if not row:
            return
        await run(
            s, "update notifications set status='sending' where key=:k", k=row["key"]
        )
    uid = row["uid"]
    status = "blocked"
    if not row["unreachable"]:
        try:
            if (
                row["key"].startswith("issued:")
                and "Оплата прошла" in row["body"]
                and env("BOT_BANNERS", "1") == "1"
            ):
                from .banners import photo

                try:
                    await photo(
                        uid, row["body"], kb.keyboard([kb.SUB, kb.BACK]), "success"
                    )
                except TelegramBadRequest:
                    await send(uid, row["body"], None, None, None)
            else:
                await send(uid, row["body"], row["kind"], row["media"], row["buttons"])
            status = "sent"
        except TelegramForbiddenError:
            status = "blocked"
        except TelegramBadRequest:
            status = "failed"
        except TelegramRetryAfter as exc:
            await redis.set("vpn:notify:pause", "1", ex=exc.retry_after + 1)
            status = "queued"
        # Timeouts and transport errors propagate, leaving 'sending' for operator review.
    async with tx() as s:
        if status == "blocked":
            await run(s, "update users set unreachable=true where id=:u", u=uid)
        await run(
            s,
            """update notifications set status=case when :state='queued'
            and exists(select 1 from broadcasts where id=:b and status='canceled')
            then 'canceled' else :state end where key=:k""",
            state=status,
            k=row["key"],
            b=row["broadcast"],
        )


async def reminders(s):
    if await one(s, "select 1 from settings where key='reminders' and value='0'"):
        return
    await run(
        s,
        """insert into notifications(key,uid,body)
        select 'expiry:' || uid || ':' || extract(epoch from expires_at) || ':' || period,
          uid,case when period=0 then cast(:ended as text)
          else cast(:header as text) || case when period=1 then cast(:day as text)
          when period=3 then cast(:three as text) else cast(:week as text) end end ||
          chr(10)||chr(10)||'<b>'||to_char(expires_at at time zone 'Europe/Moscow','DD.MM.YYYY HH24:MI') ||
          ' МСК</b>' || chr(10)||chr(10)||cast(:hint as text)
        from (select v.uid,v.expires_at,case
          when expires_at<=now() then 0 when expires_at<=now()+interval '24 hours' then 1
          when expires_at<=now()+interval '3 days' then 3 else 7 end as period
          from subscriptions v join users u on u.id=v.uid
          where not u.unreachable and not u.blocked and status in ('ACTIVE','EXPIRED','LIMITED')
          and (not v.trial or expires_at<=now()+interval '24 hours') and expires_at between now()-interval '24 hours' and now()+interval '7 days') due
        on conflict do nothing""",
        ended=t.REMINDER_END,
        header=t.REMINDER_ACTIVE,
        day=t.REMINDER_DAY,
        three=t.REMINDER_THREE,
        week=t.REMINDER_WEEK,
        hint=t.REMINDER_HINT,
    )


async def tick():
    if await redis.set("vpn:notify:periodic", "1", nx=True, ex=60):
        async with tx() as s:
            await reminders(s)
            await run(
                s,
                """update broadcasts b set status='done' where status='running'
                and not exists(select 1 from notifications n
                where n.broadcast=b.id and n.status in ('queued','sending'))""",
            )
    if not await redis.exists("vpn:notify:pause") and await redis.set(
        "vpn:notify:rate", "1", nx=True, px=60
    ):
        await deliver()


async def prompt(msg, uid, state, text):
    sent = await msg.answer(text, reply_markup=ForceReply(selective=True))
    await redis.set(f"vpn:compose:{uid}:{sent.message_id}", state, ex=1800)


async def preview(uid, row):
    await send(uid, row["body"], row["kind"], row["media"], row["buttons"])
    bid = row["id"]
    revision = t.token(json.dumps(row["buttons"]))[:10]
    await bot.send_message(
        uid,
        t.audience_preview(AUDIENCES.get(row["audience"], row["audience"])),
        reply_markup=kb.keyboard(
            [
                (t.CAMPAIGN_SEND, f"b:send:{bid}:{revision}"),
                (t.CAMPAIGN_EDIT, f"b:buttons:{bid}"),
                (t.CANCEL, f"b:stop:{bid}"),
            ]
        ),
    )


async def handle_campaign(event):
    uid = event.from_user.id
    if uid not in admins:
        return False
    callback = isinstance(event, CallbackQuery)
    msg = event.message if callback else event
    if callback:
        if not (event.data or "").startswith("b:"):
            return False
        action = event.data[2:]
    elif msg.reply_to_message:
        action = await redis.get(f"vpn:compose:{uid}:{msg.reply_to_message.message_id}")
        if not action:
            return False
    else:
        return False

    op, _, arg = action.partition(":")
    bid, _, revision = arg.partition(":")
    if callback and op == "new":
        return (
            await prompt(
                msg,
                uid,
                "compose:" + arg,
                t.CAMPAIGN_NEW,
            )
            or True
        )
    if callback and op == "buttons":
        return (
            await prompt(
                msg,
                uid,
                "links:" + bid,
                t.CAMPAIGN_BUTTONS,
            )
            or True
        )

    rows = [BACK]
    preview_row = None
    async with tx() as s:
        if op == "menu":
            rows = [(label, "b:new:" + key) for key, label in AUDIENCES.items()]
            rows += [
                (t.SQUAD + " · " + r["name"][:40], "b:new:squad:" + r["id"])
                for r in await many(
                    s, "select id,name from squads where present order by name limit 70"
                )
            ]
            rows += [
                (
                    f"{LABELS[b['status']]} · {t.date(b['created_at'])}",
                    "b:stat:" + b["id"],
                )
                for b in await many(
                    s,
                    """select * from broadcasts where uid=:u
                       order by (status='running') desc,created_at desc limit 12""",
                    u=uid,
                )
            ]
            rows.append((t.BACK, "a:menu"))
            body = t.CAMPAIGN_MENU
        elif not callback and op == "compose":
            kind, media = (
                ("photo", msg.photo[-1].file_id)
                if msg.photo
                else (("video", msg.video.file_id) if msg.video else ("text", None))
            )
            if not msg.text and not media:
                raise Problem(t.MEDIA_ONLY)
            bid = uuid4().hex
            preview_row = await one(
                s,
                """insert into broadcasts(id,uid,audience,body,kind,media)
                values(:id,:u,:a,:body,:k,:m) returning *""",
                id=bid,
                u=uid,
                a=arg,
                body=msg.html_text or "",
                k=kind,
                m=media,
            )
        elif not callback and op == "links":
            try:
                buttons = t.buttons(msg.text or "")
                if not buttons:
                    raise ValueError
            except ValueError:
                raise Problem(t.BUTTON_FORMAT) from None
            preview_row = await one(
                s,
                """update broadcasts set buttons=cast(:buttons as jsonb)
                where id=:b and uid=:u and status='draft' returning *""",
                buttons=json.dumps(buttons),
                b=bid,
                u=uid,
            )
            if not preview_row:
                raise Problem(t.DRAFT_CLOSED)
        elif callback and op in ("stat", "stop", "send"):
            row = await one(
                s,
                "select * from broadcasts where id=:b and uid=:u for update",
                b=bid,
                u=uid,
            )
            if not row:
                raise Problem(t.BROADCAST_MISSING)
            if op == "send":
                if revision != t.token(json.dumps(row["buttons"]))[:10]:
                    raise Problem(t.BUTTONS_CHANGED)
                await start(s, uid, bid)
            elif op == "stop":
                await cancel(s, uid, bid)
            elif row["status"] == "draft":
                preview_row = row
            status = (await one(s, "select status from broadcasts where id=:b", b=bid))[
                "status"
            ]
            body = t.campaign_state(LABELS[status])
            for stat in await many(
                s,
                "select status,count(*) as n from notifications where broadcast=:b group by status",
                b=bid,
            ):
                body += f"\n{LABELS[stat['status']]}: {stat['n']}"
            if status == "running":
                rows = [
                    (t.REFRESH, "b:stat:" + bid),
                    (t.STOP, "b:stop:" + bid),
                    BACK,
                ]
        else:
            raise Problem(t.REOPEN_CAMPAIGN)
        await run(
            s,
            "insert into audit(uid,action) values(:u,:a)",
            u=uid,
            a=f"broadcast {op} {bid}",
        )
    if preview_row:
        await preview(uid, preview_row)
    elif callback:
        await show(msg, body, kb.keyboard(rows), edit=True)
    return True
