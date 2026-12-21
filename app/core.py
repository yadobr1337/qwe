import time
from datetime import datetime, UTC, timedelta
from html import escape
from uuid import uuid5, NAMESPACE_URL
from dateutil.relativedelta import relativedelta
from . import rw
from .config import admins, demo, preview
from .db import Problem, tx, one, run, alert, notify, settings


def extend(start, months):
    return start + relativedelta(months=months)


async def register(uid, username):
    async with tx() as s:
        await run(
            s,
            """insert into users(id,username) values(:u,:n) on conflict(id)
        do update set username=excluded.username,unreachable=false""",
            u=uid,
            n=username,
        )


async def accept(uid, version):
    async with tx() as s:
        cfg = await settings(s)
        if not cfg["offer_url"] or not version or version != cfg["offer_version"]:
            raise Problem("Условия обновились. Откройте /start.")
        await run(
            s,
            "insert into consents(uid,version) values(:u,:v) on conflict do nothing",
            u=uid,
            v=version,
        )


async def lock_user(s, uid):
    user = await one(s, "select * from users where id=:u for update", u=uid)
    if not user:
        raise Problem("Сначала откройте /start.")
    return user


async def current(s, uid):
    old = await one(s, "select remote from subscriptions where uid=:u", u=uid)
    return await rw.find(uid, old and old["remote"])


async def save(s, uid, row):
    if row["telegramId"] != uid:
        raise Problem("Ошибка привязки VPN.")
    groups = row["activeInternalSquads"]
    data = dict(
        uid=uid,
        remote=row["uuid"],
        squad=groups[0]["uuid"] if groups else None,
        status=row["status"],
        expires_at=datetime.fromisoformat(row["expireAt"]),
        devices=row["hwidDeviceLimit"],
        traffic=row["userTraffic"]["usedTrafficBytes"],
    )
    await run(
        s,
        """insert into subscriptions(uid,remote,squad,status,expires_at,devices,traffic)
    values(:uid,:remote,:squad,:status,:expires_at,:devices,:traffic)
    on conflict(uid) do update set squad=:squad,status=:status,expires_at=:expires_at,
    devices=:devices,traffic=:traffic,synced_at=now()""",
        **data,
    )
    return dict(data, url=row["subscriptionUrl"])


async def sync(uid):
    async with tx() as s:
        await lock_user(s, uid)
        row = await current(s, uid)
        if row:
            return await save(s, uid, row)


async def devices(uid):
    data = await sync(uid)
    return await rw.devices(data["remote"]) if data else []


async def unlink(uid, hwid):
    data = await sync(uid)
    if not data or not any(d["hwid"] == hwid for d in await rw.devices(data["remote"])):
        raise Problem("Устройство уже отвязано.")
    await rw.unlink(data["remote"], hwid)


async def inventory(s):
    # Serialize the panel snapshot with assignment and manual transfers.
    await run(s, "select pg_advisory_xact_lock(1785001)")
    groups = await rw.squads()
    await run(s, "update squads set present=false")
    for g in groups:
        await run(
            s,
            """insert into squads(id,name,used) values(:id,:name,:n)
        on conflict(id) do update set name=:name,used=:n,present=true""",
            id=g["uuid"],
            name=g["name"],
            n=g["info"]["membersCount"],
        )
    await run(s, "update squads set enabled=false where not present")


async def refresh_squads():
    async with tx() as s:
        await inventory(s)


async def choose(s, uid, desired=None):
    # A reservation survives the interval between checkout and provisioning.
    return await one(
        s,
        """select * from (
        select q.*, q.used+(select count(distinct o.uid) from orders o
          where o.squad=q.id and o.status in ('pending','paid') and o.delivery in ('planned','waiting')
          and not o.renewal and o.uid<>:u) as occupied
        from squads q where present and
        (case when cast(:d as text) is null then enabled else id=:d end)
        ) t where occupied<capacity order by priority,occupied::numeric/capacity desc,id limit 1""",
        u=uid,
        d=desired,
    )


async def checkout(uid, months, currency, request_id, email=None):
    trial = currency == "DEMO"
    if trial and (not demo() or uid not in admins):
        raise Problem("Тест доступен только администратору.")
    if demo() and currency in ("XTR", "RUB"):
        raise Problem("Платежи отключены.")
    oid = str(uuid5(NAMESPACE_URL, f"1vpn/{uid}/{currency}/{request_id}"))
    manual = currency == "MANUAL"
    async with tx() as s:
        user = await lock_user(s, uid)
        cfg = await settings(s)
        if user["blocked"]:
            raise Problem("Доступ ограничен.")
        if not manual:
            if cfg["maintenance"] == "1" or cfg["paused"] == "1":
                raise Problem("Покупки временно приостановлены.")
            if not cfg["offer_url"] or not await one(
                s,
                "select 1 from consents where uid=:u and version=:v",
                u=uid,
                v=cfg["offer_version"],
            ):
                raise Problem("Примите действующую оферту в /start.")
        existing = await one(s, "select * from orders where id=:i", i=oid)
        if existing:
            if existing["months"] != months:
                raise Problem("Обновите выбор тарифа.")
            return existing
        if await one(
            s,
            "select 1 from orders where uid=:u and status in ('pending','paid') and delivery in ('planned','waiting')",
            u=uid,
        ):
            raise Problem(
                "У вас уже есть незавершённый заказ. Проверьте историю покупок."
            )
        if months == 0:
            if currency not in ("XTR", "DEMO"):
                raise Problem("Недоступный способ оплаты.")
            amount = 0 if trial else int(cfg["slot_stars"])
            if not trial and not 1 <= amount <= 10000:
                raise Problem("Дополнительные устройства пока недоступны.")
        else:
            tariff = await one(
                s, "select * from tariffs where id=:m for share", m=months
            )
            if not tariff or not (manual or trial) and not tariff["enabled"]:
                raise Problem("Тариф недоступен.")
            amount = {
                "DEMO": 0,
                "MANUAL": 0,
                "XTR": tariff["stars"],
                "RUB": tariff["price"],
            }[currency]
            if not (manual or trial) and not amount:
                raise Problem("Оплата недоступна.")
            limit = user["devices"] or int(cfg["devices"]) or tariff["devices"]
            traffic = tariff["traffic"]
        row = await current(s, uid)
        sub = await save(s, uid, row) if row else {}
        squad = sub.get("squad")
        if (
            months
            and sub
            and sub["status"] == "ACTIVE"
            and sub["expires_at"] > datetime.now(UTC)
            and not user["devices"]
        ):
            # Keep purchased extra slots when renewing early, until the extended expiry.
            if await one(
                s,
                "select 1 from orders where uid=:u and months=0 and status='paid' and delivery='done' and target_at>now()",
                u=uid,
            ):
                limit = max(limit, sub["devices"] or 0)
        if months == 0:
            if (
                not squad
                or sub["status"] != "ACTIVE"
                or sub["expires_at"] <= datetime.now(UTC)
                or not sub["devices"]
                or sub["devices"] >= 1000
            ):
                raise Problem("Нужна активная подписка с ограничением устройств.")
            limit = sub["devices"] + 1
            traffic = row.get("trafficLimitBytes", 0)
        if not squad:
            await inventory(s)
            option = await choose(s, uid)
            squad = option and option["id"]
        if squad:
            return await one(
                s,
                """insert into orders(id,uid,months,amount,currency,devices,traffic,squad,remote,status,renewal,email,demo)
            values(:id,:u,:m,:a,:c,:d,:t,:q,:r,:status,:renew,:email,:demo) returning *""",
                id=oid,
                u=uid,
                m=months,
                a=amount,
                c="MANUAL" if trial else currency,
                demo=trial,
                d=limit,
                t=traffic,
                q=squad,
                r=sub.get("remote"),
                status="paid" if manual or trial else "pending",
                renew=bool(months and sub.get("squad")),
                email=email,
            )
        await alert(
            s,
            f"capacity:{int(time.time() // 3600)}",
            "Нет свободных мест. Проверьте сквады.",
        )
    raise Problem("Свободных мест пока нет. Попробуйте позже.")


async def grant(uid, months, request_id):
    order = await checkout(uid, months, "MANUAL", request_id)
    await deliver(order["id"])
    return order


async def locked_order(s, oid):
    row = await one(s, "select uid from orders where id=:i", i=oid)
    if not row:
        return
    user = await lock_user(s, row["uid"])
    if user["blocked"]:
        raise Problem("Пользователь заблокирован.")
    return await one(
        s,
        "select * from orders where id=:i and status='paid' and delivery in ('waiting','planned') for update",
        i=oid,
    )


async def deliver(oid):
    # Commit the absolute target BEFORE a remote write. Retries reuse it.
    async with tx() as s:
        o = await locked_order(s, oid)
        if not o:
            return
        uid = o["uid"]
        if not o["target_at"]:
            # A delayed charge can arrive for an invoice already marked canceled.
            # Finish any earlier remote write before planning another period.
            if await one(
                s,
                "select 1 from orders where uid=:u and status='paid' and delivery='planned' and id<>:i",
                u=uid,
                i=oid,
            ):
                raise Problem("Ожидается выдача предыдущего заказа.")
            row = await current(s, uid)
            if not o["months"] and (
                not row
                or row["status"] != "ACTIVE"
                or datetime.fromisoformat(row["expireAt"]) <= datetime.now(UTC)
            ):
                raise Problem("Срок подписки истёк. Проверьте заказ устройства.")
            if not row or not row["activeInternalSquads"]:
                await inventory(s)
                slot = await choose(s, uid)
                if not slot:
                    raise Problem("Нет мест для выдачи.")
                await run(
                    s, "update orders set squad=:q where id=:i", q=slot["id"], i=oid
                )
            now = datetime.now(UTC).replace(microsecond=0)
            start = max(now, datetime.fromisoformat(row["expireAt"])) if row else now
            await run(
                s,
                "update orders set delivery='planned',target_at=:t where id=:i",
                i=oid,
                t=extend(start, o["months"]),
            )
    async with tx() as s:
        o = await locked_order(s, oid)
        if not o:
            return
        row = await current(s, uid)
        if not o["months"]:
            if (
                not row
                or row["status"] != "ACTIVE"
                or datetime.fromisoformat(row["expireAt"]) != o["target_at"]
                or row["hwidDeviceLimit"] not in (o["devices"] - 1, o["devices"])
            ):
                raise Problem(
                    "Условия подписки изменились. Проверьте заказ устройства."
                )
            if row["hwidDeviceLimit"] != o["devices"]:
                row = await rw.write(uid, row["uuid"], hwidDeviceLimit=o["devices"])
            sub = await save(s, uid, row)
            if sub["devices"] != o["devices"]:
                raise Problem("Панель не подтвердила новый лимит.")
            await run(
                s,
                "update orders set delivery='done',activated_at=now() where id=:i",
                i=oid,
            )
            await notify(
                s,
                uid,
                "issued:" + oid,
                f"Лимит устройств увеличен до {o['devices']}. Срок подписки не изменился.",
            )
            return
        groups = [x["uuid"] for x in row["activeInternalSquads"]] if row else []
        if not groups:
            await inventory(s)
            slot = await choose(s, uid)
            if not slot:
                raise Problem("Нет мест для выдачи.")
            groups = [slot["id"]]
            await run(s, "update orders set squad=:q where id=:i", q=groups[0], i=oid)
        target = o["target_at"]
        if row:
            target = max(target, datetime.fromisoformat(row["expireAt"]))
        body = dict(
            status="ACTIVE",
            expireAt=target.isoformat(),
            hwidDeviceLimit=o["devices"],
            trafficLimitBytes=o["traffic"],
        )
        if not row or not row["activeInternalSquads"]:
            body["activeInternalSquads"] = groups
        result = await rw.write(uid, row and row["uuid"], **body)
        sub = await save(s, uid, result)
        if (
            sub["status"] != "ACTIVE"
            or sub["expires_at"] < target
            or sub["squad"] not in groups
            or sub["devices"] != o["devices"]
            or not sub["url"].startswith("https://")
        ):
            raise Problem("Панель не подтвердила активацию.")
        await run(
            s,
            "update orders set delivery='done',activated_at=now(),remote=:r,squad=:q where id=:i",
            r=sub["remote"],
            q=sub["squad"],
            i=oid,
        )
        action = "продлена" if o["renewal"] else "активирована"
        await notify(
            s,
            uid,
            "issued:" + oid,
            f"🧪 Тестовая подписка {action}. Подключения к VPN нет."
            if preview()
            else f'<b>1VPN · Подписка {action}</b>\nДо {target:%d.%m.%Y}\n<a href="{escape(sub["url"])}">Подключиться</a>',
        )


async def modify(uid, **changes):
    async with tx() as s:
        await lock_user(s, uid)
        if (
            await one(
                s,
                "select 1 from orders where uid=:u and delivery='planned' and status='paid'",
                u=uid,
            )
            and "blocked" not in changes
        ):
            raise Problem("Сначала завершите выдачу заказа.")
        row = await current(s, uid)
        body = {}
        if "blocked" in changes:
            await run(
                s,
                "update users set blocked=:b where id=:u",
                b=changes["blocked"],
                u=uid,
            )
            body["status"] = "DISABLED" if changes["blocked"] else "ACTIVE"
        if "devices" in changes:
            await run(
                s,
                "update users set devices=:d where id=:u",
                d=changes["devices"],
                u=uid,
            )
            body["hwidDeviceLimit"] = changes["devices"]
        if "days" in changes or "squad" in changes:
            if not row:
                raise Problem("Сначала выдайте подписку.")
            if "days" in changes:
                target = max(
                    datetime.fromisoformat(row["expireAt"]), datetime.now(UTC)
                ) + timedelta(days=changes["days"])
                if target <= datetime.now(UTC):
                    raise Problem("Дата должна быть в будущем.")
                body["expireAt"] = target.isoformat()
            if "squad" in changes:
                await inventory(s)
                if not await choose(s, uid, changes["squad"]):
                    raise Problem("Сквад недоступен или заполнен.")
                body["activeInternalSquads"] = [changes["squad"]]
        if row:
            await save(s, uid, await rw.write(uid, row["uuid"], **body))
