"""Operator console. No subscription URLs or payment credentials in responses."""

import json
import re
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

from . import admin, core, day_jobs, payments, reports, rw
from . import yoo, legal, promo
from .config import admins, demo, env, bot
from .db import Problem, many, one, run, settings, tx
from .portal_auth import admin_uid
from .reports import integer

tick = day_jobs.tick
router = APIRouter(prefix="/admin")
ui = Path(__file__).with_name("dashboard_ui")
headers = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'",
    "Referrer-Policy": "no-referrer",
}


@router.get("")
@router.get("/")
async def home():
    return FileResponse(ui / "index.html", headers=headers)


@router.get("/static/{name}")
async def static(name: str):
    if name not in ("app.js", "app.css"):
        raise HTTPException(404)
    return FileResponse(ui / name, headers=headers)


async def role(s, uid):
    if uid not in admins:
        raise HTTPException(403)
    r = await one(s, "select value from settings where key=:k", k=f"role:{uid}")
    return r["value"] if r else "owner"


async def can_manage(uid):
    async with tx() as s:
        return await role(s, uid) == "owner"


async def squads(s):
    return await many(
        s,
        """select q.*,(select count(distinct o.uid) from orders o
    where o.squad=q.id and not renewal and delivery in ('waiting','planned')
    and (status='paid' or (status='pending' and reserve_until>now()))
    and not exists(select 1 from subscriptions v where v.uid=o.uid and v.squad=q.id and v.expires_at>now()))
    as reserved from squads q order by priority,name,id""",
    )


USERS = """select u.id,u.username,u.blocked,u.ban_until,u.ban_reason,u.ban_sync,u.created_at,u.trial_used_at,
v.status,v.remote,v.devices,v.traffic,v.expires_at,v.squad,v.trial,v.synced_at
from users u left join subscriptions v on v.uid=u.id """
ORDER = """select o.id,p.id as payment,o.uid,u.username,o.months,o.devices,o.amount,o.currency,o.refunded,
o.status,o.delivery,o.created_at,o.renewal,o.trial,o.period_days,o.period_months
from orders o join users u on u.id=o.uid left join payments p on p.order_id=o.id """


async def overview(s, period):
    info = await one(
        s,
        """select count(*) filter(where u.blocked) as blocked,
    count(*) filter(where v.trial and v.status='ACTIVE' and not u.blocked and expires_at>now()) as trials,
    count(*) filter(where not v.trial and v.status='ACTIVE' and not u.blocked and expires_at>now()
    and exists(select 1 from orders o where o.uid=u.id and currency!='MANUAL' and months>0
    and delivery='done' and o.status='paid')) as paid,
    count(*) filter(where u.trial_used_at is not null) as tested,
    count(*) filter(where exists(select 1 from orders o where o.uid=u.id and o.currency!='MANUAL' and
    o.months>0 and o.status='paid' and o.paid_at>=u.trial_used_at)) as converted,
    max(synced_at) as synced from users u left join subscriptions v on v.uid=u.id""",
    )
    stats = await reports.statistics(s, period)
    return {
        "info": info,
        "stats": {
            r["Показатель"]: r["Значение"]
            for r in stats
            if not r["Показатель"].startswith("Сквад ")
        },
        "squads": await squads(s),
        "demo": demo(),
        "sales_locked": bool((await settings(s)).get("sales_locked"))
        and env("SHOP_ORDER_TERMS") != "1",
        "yoo": (await yoo.current(s)).ready,
        "rw": bool(env("REMNAWAVE_TOKEN")),
        "bars": await many(
            s,
            """select to_char(d,'DD.MM') as day,(select count(*) from users
        where created_at at time zone 'Europe/Moscow'>=d and created_at at time zone 'Europe/Moscow'<d+interval '1 day') as n
        from generate_series(date_trunc('day',now() at time zone 'Europe/Moscow')-interval '13 days',
        now() at time zone 'Europe/Moscow',interval '1 day') d order by d""",
        ),
    }


KEYS = [
    "notice",
    "maintenance",
    "paused",
    "reminders",
    "devices",
    "trial_enabled",
    "trial_hours",
    "slot_stars",
    "slot_price",
    "offer_url",
    "offer_version",
    "support",
    "privacy_url",
    "site_url",
    "channel_url",
    "ios",
    "android",
    "windows",
    "macos",
    "linux",
    "androidtv",
    "ios_app",
    "android_app",
    "windows_app",
    "macos_app",
    "linux_app",
    "androidtv_app",
]


async def read(s, page, actor, q, status, offset, sort):
    if page in ("promos", "legal"):
        if await role(s, actor) != "owner":
            raise HTTPException(403, "Только для владельца.")
        if page == "legal":
            return await legal.drafts(s)
        return await promo.listing(s, 50, offset)
    if page == "overview":
        return await overview(s, status or "1")
    if page == "squads":
        return await squads(s)
    if page == "users":
        order = {
            "name": "u.username",
            "end": "v.expires_at desc nulls last",
            "new": "u.created_at desc",
        }.get(sort, "u.created_at desc")
        return await many(
            s,
            USERS
            + """ where (:q='' or cast(u.id as text)=:q or v.remote=:q or u.username ilike '%'||:q||'%')
        and (:f='' or (:f='blocked' and blocked) or (:f='expired' and v.expires_at<=now())
        or (:f in ('active','trial') and v.status='ACTIVE' and v.expires_at>now() and not blocked and (:f='active' or v.trial)))
        order by """
            + order
            + ",u.id limit 50 offset :o",
            q=q.lstrip("@"),
            f=status,
            o=offset,
        )
    if page == "card":
        uid = integer(q, 1, 2**63 - 1)
        user = await one(s, USERS + " where u.id=:u", u=uid)
        if not user:
            raise Problem("Пользователь не найден.")
        return {
            "user": user,
            "squads": await squads(s),
            "orders": await many(
                s, ORDER + " where o.uid=:u order by o.created_at desc limit 50", u=uid
            ),
            "audit": await many(
                s,
                "select * from audit where action ~ :pattern order by id desc limit 30",
                pattern=rf"\m{uid}\M",
            ),
        }
    if page in ("payments", "csv"):
        rows = await many(
            s,
            ORDER
            + """where (:q='' or cast(o.uid as text)=:q or o.id=:q or p.id=:q or u.username ilike :q)
        and (:f='' or o.status=:f or o.currency=:f) order by o.created_at desc,o.id limit :l offset :o""",
            q=q.lstrip("@"),
            f=status,
            l=50 if page == "payments" else None,
            o=offset,
        )
        if page == "csv":
            return Response(
                reports.csv_data(rows),
                media_type="text/csv",
                headers={
                    **headers,
                    "Content-Disposition": "attachment; filename=orders.csv",
                },
            )
        return rows
    if page == "settings":
        cfg = await settings(s)
        return {
            "cfg": {k: cfg.get(k, "1" if k == "reminders" else "") for k in KEYS},
            "yoo": dict(
                await yoo.summary(s),
                locked=bool(cfg.get("sales_locked") and not cfg.get("shop_review")),
                review=bool(cfg.get("shop_review")),
                paused=cfg["paused"] == "1" or cfg["maintenance"] == "1",
            )
            if (await role(s, actor)) == "owner"
            else None,
            "roles": {str(u): await role(s, u) for u in admins},
            "me": actor,
        }
    if page == "tariffs":
        return await many(s, "select * from tariffs order by id")
    if page == "log":
        return await many(
            s, "select * from audit order by id desc limit 50 offset :o", o=offset
        )
    if page == "jobs":
        return {
            "squads": await squads(s),
            "jobs": await many(
                s,
                """select j.*,count(t.uid) as n,count(*) filter(where state='done') as ok,
        count(*) filter(where state='failed') as failed,max(t.error) as error
        from day_jobs j left join day_targets t on j.id=t.job where confirmed_at is not null
        group by j.id order by confirmed_at desc limit 50""",
            ),
        }
    if page == "broadcasts":
        return await many(
            s,
            """select b.id,b.status,b.audience,b.created_at,
      count(n.key) as n,count(*) filter(where n.status='sent') as ok,count(*) filter(where n.status in ('blocked','failed')) as errors
      from broadcasts b left join notifications n on n.broadcast=b.id group by b.id order by b.created_at desc limit 50""",
        )
    raise HTTPException(404)


@router.get("/api/{page}")
async def query(
    page: str,
    response: Response,
    uid: int = Depends(admin_uid),
    q: str = "",
    status: str = "",
    offset: int = 0,
    sort: str = "new",
):
    response.headers.update(headers)
    try:
        async with tx() as s:
            await role(s, uid)
            return await read(s, page, uid, q[:256], status, max(offset, 0), sort)
    except Problem as exc:
        raise HTTPException(400, str(exc)) from None


def required(value, limit=500):
    if not value.strip() or len(value) > limit:
        raise Problem("Заполните обязательные поля.")
    return value.strip()


async def setting(s, k, v):
    if k not in KEYS:
        raise Problem("Настройка недоступна.")
    if k in ("maintenance", "paused", "reminders", "trial_enabled"):
        integer(v, 0, 1)
    elif k == "trial_hours":
        integer(v, 1, 8760)
    elif k == "slot_price":
        integer(v, 0)
    elif k in ("devices", "slot_stars", "notice", "offer_version"):
        admin.setting(k, v)
    elif v:
        admin.setting("ios", v)
    if (
        k == "offer_version"
        and v != (await settings(s))[k]
        and await one(s, "select 1 from consents where version=:v limit 1", v=v)
    ):
        raise Problem("Эта версия уже использована.")
    await run(
        s,
        "insert into settings(key,value) values(:k,:v) on conflict(key) do update set value=:v",
        k=k,
        v=v,
    )


async def tariff(s, d):
    devices = integer(d["devices"], 1, 1000)
    days = integer(d["days"], 0, 3650)
    months = integer(d["months"], 0, 120)
    if bool(days) == bool(months):
        raise Problem("Задайте срок либо в днях, либо в месяцах.")
    archive = d.get("archived") == "1"
    await run(
        s,
        """insert into tariffs(id,price,stars,devices,max_devices,period_days,period_months,extra_price,enabled,archived)
    values(:i,:p,:stars,:d,:m,:days,:months,:e,:on,:a)
    on conflict(id) do update set price=:p,stars=:stars,devices=:d,max_devices=:m,period_days=:days,period_months=:months,
    extra_price=:e,enabled=:on,archived=:a""",
        i=integer(d["id"]),
        p=integer(d["price"], 0),
        stars=integer(d["stars"], 0, 10000),
        d=devices,
        m=integer(d["max_devices"], devices, 1000),
        days=days,
        months=months,
        e=integer(d["extra_price"], 0),
        on=not archive and d.get("enabled") == "1",
        a=archive,
    )


async def broadcast(s, actor, d):
    audience = d["audience"]
    if audience not in ("all", "active", "trial", "expired"):
        raise Problem("Выберите аудиторию.")
    media = d.get("media", "")
    if media and not re.fullmatch(r"[a-zA-Z0-9_-]{10,512}", media):
        raise Problem("Укажите file_id фото.")
    body = required(d["body"], 1024 if media else 4000)
    buttons = []
    for line in d.get("buttons", "").splitlines():
        label, _, url = line.partition("|")
        buttons.append([required(label, 48), admin.setting("ios", url.strip())])
    if len(buttons) > 8:
        raise Problem("Допускается до 8 кнопок.")
    bid = str(uuid4())
    await run(
        s,
        """insert into broadcasts(id,uid,audience,body,kind,media,buttons)
    values(:b,:u,:a,:t,:k,:m,cast(:p as jsonb))""",
        b=bid,
        u=actor,
        a=audience,
        t=escape(body),
        k="photo" if media else "text",
        m=media,
        p=json.dumps(buttons),
    )
    return {"job": bid, "text": body, "audience": audience, "buttons": buttons}


async def send_broadcast(s, actor, bid):
    row = await one(
        s,
        """update broadcasts set status='running' where uid=:u and id=:b and status='draft'
    and created_at>now()-interval '30 minutes' returning audience,body""",
        u=actor,
        b=bid,
    )
    if not row:
        raise Problem("Рассылка уже запущена или предпросмотр устарел.")
    await run(
        s,
        """insert into notifications(key,uid,body,broadcast)
        select :prefix||cast(u.id as text),u.id,:t,:b from users u left join subscriptions v on v.uid=u.id
        where not u.unreachable and not u.blocked and
        (:a='all' or (:a='expired' and v.expires_at<=now()) or
        (:a in ('active','trial') and v.status='ACTIVE' and v.expires_at>now() and (:a='active' or v.trial)))
        on conflict do nothing""",
        prefix="campaign:" + bid + ":",
        t=row["body"],
        b=bid,
        a=row["audience"],
    )


async def act(s, actor, action, d):
    if action == "refresh":
        await core.inventory(s)
        for group in await many(s, "select id from squads where present"):
            try:
                nodes = await rw.accessible_nodes(group["id"])
            except (ValueError, KeyError, Problem):
                nodes = None
            await run(
                s,
                "update squads set nodes=cast(:nodes as jsonb) where id=:id",
                nodes=json.dumps(nodes),
                id=group["id"],
            )
    elif action == "squad":
        capacity = integer(d["capacity"], 0)
        if d.get("enabled") == "1" and not capacity:
            raise Problem("Задайте лимит.")
        await run(s, "select pg_advisory_xact_lock(1785001)")
        if not await one(
            s,
            """update squads set capacity=:c,priority=:p,enabled=:e where id=:i and present returning id""",
            c=capacity,
            p=integer(d["priority"], 0),
            e=d.get("enabled") == "1",
            i=d["id"],
        ):
            raise Problem("Сквад недоступен.")
    elif action == "role":
        target = integer(d["uid"], 1, 2**63 - 1)
        if (
            target == actor
            or target not in admins
            or d["role"] not in ("viewer", "editor", "owner")
        ):
            raise Problem("Недоступная роль.")
        await run(
            s,
            "insert into settings(key,value) values(:k,:v) on conflict(key) do update set value=:v",
            k=f"role:{target}",
            v=d["role"],
        )
    elif action == "setting":
        await setting(s, d["key"], d["value"])
    elif action == "tariff":
        await tariff(s, d)
    elif action == "draft":
        return await day_jobs.draft(
            s,
            actor,
            required(d["audience"]),
            integer(d["days"], 1, 3650),
            required(d["reason"]),
            d.get("send") == "1",
        )
    elif action == "confirm":
        await day_jobs.confirm(s, actor, d["job"])
    elif action == "retry":
        await run(
            s,
            "update day_targets set state='queued',error=null where job=:j and state='failed'",
            j=d["job"],
        )
    elif action == "broadcast":
        return await broadcast(s, actor, d)
    elif action == "send":
        await send_broadcast(s, actor, d["job"])
    elif action == "check":
        if demo() or not await one(
            s,
            "select 1 from payments p join orders o on o.id=p.order_id where o.id=:i and currency='RUB'",
            i=d["id"],
        ):
            raise Problem("Сверка недоступна.")
        await payments.check(d["id"])
    else:
        uid = integer(d["uid"], 1, 2**63 - 1)
        if action == "move":
            await core.modify(uid, squad=str(UUID(d["squad"])))
        elif action == "limit":
            await core.modify(uid, devices=integer(d["devices"], 1, 1000))
        elif action == "devices":
            rows = await core.devices(uid)
            return {
                "devices": [
                    [r.get("deviceModel"), r.get("platform"), r.get("osVersion")]
                    for r in rows
                ]
            }
        elif action == "sync":
            await core.sync(uid)
        else:
            await core.lock_user(s, uid)
            if action in ("ban", "unban"):
                blocked = action == "ban"
                hours = integer(d.get("hours", "0"), 0, 87600)
                reason = required(d["reason"])
                await run(
                    s, "update users set blocked=:b where id=:u", b=blocked, u=uid
                )
                await run(
                    s,
                    "update users set ban_until=:t,ban_reason=:r,ban_sync=true where id=:u",
                    u=uid,
                    r=reason,
                    t=datetime.now(UTC) + timedelta(hours=hours)
                    if blocked and hours
                    else None,
                )
                await admin.audit(s, actor, f"{action} {uid} · {hours} ч · {reason}")
            elif action == "reset":
                await run(s, "update users set trial_used_at=null where id=:u", u=uid)
            elif action in ("revoke", "clear", "expiry", "change"):
                row = await core.current(s, uid)
                if not row:
                    raise Problem("Подписка не найдена.")
                if action == "revoke":
                    await rw.revoke(row["uuid"])
                elif action == "clear":
                    for device in await rw.devices(row["uuid"]):
                        await rw.unlink(row["uuid"], device["hwid"])
                else:
                    if await one(
                        s,
                        "select 1 from orders where uid=:u and delivery='planned' and status='paid'",
                        u=uid,
                    ):
                        raise Problem("Идёт выдача заказа.")
                    before = datetime.fromisoformat(row["expireAt"])
                    when = (
                        datetime.fromisoformat(d["until"]).replace(tzinfo=UTC)
                        if action == "expiry"
                        else before + timedelta(days=integer(d["days"], -3650, 3650))
                    )
                    if before <= datetime.now(UTC) and when > datetime.now(UTC):
                        raise Problem(
                            "Для возобновления требуется новая выдача с проверкой места."
                        )
                    await core.save(
                        s,
                        uid,
                        await rw.write(uid, row["uuid"], expireAt=when.isoformat()),
                    )
            else:
                raise HTTPException(404)


@router.get("/photo/{bid}")
async def photo(bid: str, uid: int = Depends(admin_uid)):
    async with tx() as s:
        item = await one(
            s,
            """select media from broadcasts where id=:b and uid=:a and kind='photo'
        and status='draft' and created_at>now()-interval '30 minutes'""",
            a=uid,
            b=bid,
        )
    if not item:
        raise HTTPException(404)
    file = await bot.get_file(item["media"])
    if (
        not file.file_size
        or file.file_size > 10_000_000
        or not file.file_path
        or not file.file_path.startswith("photos/")
    ):
        raise HTTPException(400)
    image = await bot.download_file(file.file_path)
    return Response(image.read(), headers=headers, media_type="image/jpeg")


@router.post("/api/{action}")
async def write(action: str, request: Request, uid: int = Depends(admin_uid)):
    try:
        if len(await request.body()) > 32768:
            raise HTTPException(413)
        d = await request.json()
        if not isinstance(d, dict) or not all(isinstance(v, str) for v in d.values()):
            raise HTTPException(400)
        async with tx() as s:
            level = await role(s, uid)
            if level != "owner" and (
                level != "editor"
                or action
                not in ("refresh", "sync", "limit", "move", "check", "devices")
            ):
                raise HTTPException(403, "Недостаточно прав.")
            if action == "legal":
                await legal.save(s, d["kind"], d["body"])
                await admin.audit(s, uid, "Черновик · " + legal.TITLES[d["kind"]])
                return {"ok": True}
            if action in ("promo", "togglepromo"):
                if action == "promo":
                    code = await promo.manage(s, d["code"], d["pct"])
                    note = d["pct"] + "%"
                else:
                    active = bool(integer(d["enabled"], 0, 1))
                    code = await promo.manage(s, d["code"], enabled=active)
                    note = "включён" if active else "выключен"
                await admin.audit(s, uid, f"Веб · промокод {code} · {note}")
                return {"ok": True}
            if action == "yookassa":
                await yoo.save(s, d)
                await admin.audit(s, uid, "Веб · настройки ЮKassa")
                return {"ok": True}
            result = await act(s, uid, action, d)
            detail = " ".join(
                d[k][:100]
                for k in ("uid", "job", "id", "key", "role", "squad", "days", "devices")
                if k in d
            )
            await admin.audit(s, uid, f"Веб · {action} {detail}")
        return result or {"ok": True}
    except Problem as exc:
        raise HTTPException(400, str(exc)) from None
    except (ValueError, TypeError, KeyError, OverflowError):
        raise HTTPException(400, "Проверьте заполнение полей.") from None
