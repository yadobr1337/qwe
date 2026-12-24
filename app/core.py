from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from dateutil.relativedelta import relativedelta

from . import rw, promo
from . import templates as t
from . import yoo
from .config import admins, demo, preview, env
from .db import Problem, alert, notify, one, run, settings, tx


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


async def accept(uid, version, channel="bot"):
    async with tx() as s:
        cfg = await settings(s, uid)
        if not cfg["offer_url"] or not version or version != cfg["offer_version"]:
            raise Problem("Условия обновились. Откройте /start.")
        await run(
            s,
            "insert into consents(uid,version,channel) values(:u,:v,:channel) on conflict do nothing",
            u=uid,
            v=version,
            channel=channel,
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
    record = await one(
        s,
        """insert into subscriptions(uid,remote,squad,status,expires_at,devices,traffic)
    values(:uid,:remote,:squad,:status,:expires_at,:devices,:traffic)
    on conflict(uid) do update set squad=:squad,status=:status,expires_at=:expires_at,
    devices=:devices,traffic=:traffic,synced_at=now() returning trial""",
        **data,
    )
    return dict(data, trial=record["trial"], url=row["subscriptionUrl"])


async def sync(uid):
    async with tx() as s:
        user = await lock_user(s, uid)
        row = await current(s, uid)
        if row:
            result = await save(s, uid, row)
            if user["blocked"]:
                result["url"] = ""
            return result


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
        used = g["info"].get("activeCount")
        if used is None:
            # Offline adapters return only aggregate memberships.
            expired = await one(
                s,
                "select count(*) n from subscriptions where squad=:id and expires_at<=now()",
                id=g["uuid"],
            )
            used = max(0, g["info"]["membersCount"] - expired["n"])
        await run(
            s,
            """insert into squads(id,name,used) values(:id,:name,:n)
        on conflict(id) do update set name=:name,used=:n,present=true""",
            id=g["uuid"],
            name=g["name"],
            n=used,
        )


async def refresh_squads():
    async with tx() as s:
        await inventory(s)


async def choose(s, uid, desired=None):
    # A reservation survives the interval between checkout and provisioning.
    return await one(
        s,
        """select * from (
        select q.*, q.used+(select count(distinct o.uid) from orders o
          where o.squad=q.id and (o.status='paid' or (o.status='pending' and o.reserve_until>clock_timestamp())) and o.delivery in ('planned','waiting')
          and not o.renewal and o.uid<>:u
          and not exists(select 1 from subscriptions v where v.uid=o.uid and v.squad=q.id and v.expires_at>now())) as occupied
        from squads q where present and
        (case when cast(:d as text) is null then enabled else id=:d end)
        ) t where occupied<capacity order by priority,id limit 1""",
        u=uid,
        d=desired,
    )


WAIT = "⏳ Ожидание VPN"


def live(row):
    return bool(
        row
        and row["activeInternalSquads"]
        and datetime.fromisoformat(row["expireAt"]) > datetime.now(UTC)
    )


def quote(tariff, currency, devices, cfg):
    if (
        currency not in ("XTR", "RUB")
        or not tariff["enabled"]
        or tariff.get("archived")
    ):
        raise Problem("Тариф недоступен.")
    base = tariff["price" if currency == "RUB" else "stars"]
    unit = tariff["extra_price"] if currency == "RUB" else int(cfg["slot_stars"])
    if devices is None:
        devices = tariff["devices"]
    if (
        type(devices) is not int
        or not tariff["devices"] <= devices <= tariff["max_devices"]
    ):
        raise Problem("Проверьте количество устройств.")
    extra = devices - tariff["devices"]
    amount = base + extra * unit
    if (
        not base
        or (extra and not unit)
        or amount > (10000 if currency == "XTR" else 2147483647)
    ):
        raise Problem("Оплата недоступна.")
    return dict(amount=amount, base_amount=base, extra_devices=extra, devices=devices)


async def trial(uid):
    order = await checkout(uid, 1, "TRIAL", str(uuid4()))
    await deliver(order["id"])
    data = await sync(uid)
    if not data or not data["trial"]:
        raise Problem(WAIT)
    return data


def plan_limit(tariff, individual, cfg, active_devices=0):
    return max(
        tariff["devices"], individual or int(cfg["devices"]), active_devices or 0
    )


async def checkout(
    uid,
    months,
    currency,
    request_id,
    email=None,
    devices=None,
    expected_amount=None,
    yoo_method=None,
    review=False,
    confirmed_terms=None,
    widget=False,
):
    if yoo_method is not None and (currency != "RUB" or yoo_method not in yoo.METHODS):
        raise Problem("Выберите способ оплаты.")
    free = currency == "TRIAL"
    paid = currency in ("RUB", "XTR")
    if not (paid or free or currency in ("DEMO", "MANUAL")) or free and months != 1:
        raise Problem("Недоступный способ оплаты.")
    testing = currency == "DEMO"
    if testing and (not demo() or uid not in admins):
        raise Problem("Тест доступен только администратору.")
    if demo() and currency in ("XTR", "RUB"):
        raise Problem("Платежи отключены.")
    oid = str(uuid5(NAMESPACE_URL, f"1vpn/{uid}/{currency}/{request_id}"))
    manual = currency == "MANUAL"
    async with tx() as s:
        user = await lock_user(s, uid)
        cfg = await settings(s, uid)
        if user["blocked"]:
            raise Problem("Доступ ограничен.")
        if widget and (
            currency != "RUB"
            or months <= 0
            or yoo_method not in (None, "sbp", "bank_card")
            or not (review or confirmed_terms is not None)
        ):
            raise Problem("Проверьте параметры заказа.")
        standalone = bool(
            cfg.get("shop_review")
            and currency == "RUB"
            and months > 0
            and (yoo_method or widget)
            and (review or confirmed_terms is not None)
        )
        if (review or confirmed_terms is not None) and not (standalone or widget):
            raise Problem("Условия изменились. Войдите в магазин заново.")
        if paid and cfg.get("sales_locked") and not standalone:
            raise Problem("Покупки пока недоступны.")
        if not manual:
            if cfg["maintenance"] == "1" or cfg["paused"] == "1":
                raise Problem("Покупки временно приостановлены.")
            if not standalone and (
                not cfg["offer_url"]
                or not await one(
                    s,
                    "select 1 from consents where uid=:u and version=:v",
                    u=uid,
                    v=cfg["offer_version"],
                )
            ):
                raise Problem("Примите действующую оферту в /start.")
        if currency == "RUB" and env("YOOKASSA_CONFIG_KEY"):
            await run(s, "select pg_advisory_xact_lock(1785007)")
            store = await yoo.current(s)
            if (
                not store.ready
                or store.test
                or (yoo_method and yoo_method not in store.methods)
                or (store.receipts and not email)
            ):
                raise Problem("Настройки оплаты изменились. Откройте магазин заново.")
        existing = await one(s, "select * from orders where id=:i", i=oid)
        if existing:
            if standalone or widget:
                raise Problem("Заказ уже оформлен. Войдите снова для проверки статуса.")
            if (
                existing["months"] != months
                or existing["yoo_method"] != yoo_method
                or devices is not None
                and devices != existing["devices"]
            ):
                raise Problem("Обновите выбор тарифа.")
            return existing
        pending = await one(
            s,
            """select * from orders where uid=:u and status in ('pending','paid')
        and delivery in ('planned','waiting')""",
            u=uid,
        )
        if pending:
            if free and pending["trial"]:
                return pending
            raise Problem(
                "У вас уже есть незавершённый заказ. Проверьте историю покупок."
            )
        if free and (cfg["trial_enabled"] != "1" or user["trial_used_at"]):
            raise Problem("Пробный доступ недоступен.")
        row = await current(s, uid)
        sub = await save(s, uid, row) if row else {}
        renewal = live(row)
        squad = sub.get("squad") if renewal else None
        pm = pd = extra = base = amount = hours = traffic = 0
        addon_until = None
        if free:
            if renewal:
                raise Problem("У вас уже есть подписка.")
            limit = 1
            hours = int(cfg["trial_hours"])
            if not 1 <= hours <= 8760:
                raise Problem("Пробный доступ временно недоступен.")
        elif months == 0:
            if (
                not renewal
                or sub["status"] != "ACTIVE"
                or sub["trial"]
                or not sub["devices"]
                or manual
            ):
                raise Problem("Нужна активная платная подписка.")
            addon_until = sub["expires_at"]
            limit = sub["devices"] + 1 if devices is None else devices
            last = await one(
                s,
                """select t.max_devices, t.extra_price from orders o join tariffs t on t.id=o.months
            where o.uid=:uid and o.delivery='done' and o.months>0 order by o.activated_at desc limit 1""",
                uid=uid,
            )
            if type(limit) is not int or not sub["devices"] < limit <= (
                last["max_devices"] if last else 1000
            ):
                raise Problem("Проверьте количество устройств.")
            extra = limit - sub["devices"]
            unit = (
                (last["extra_price"] if last else int(cfg["slot_price"]))
                if currency == "RUB"
                else int(cfg["slot_stars"])
            )
            amount = 0 if testing else extra * unit
            if paid and not 1 <= amount <= (10000 if currency == "XTR" else 2147483647):
                raise Problem("Дополнительные устройства пока недоступны.")
            traffic = row.get("trafficLimitBytes", 0)
        else:
            tariff = await one(
                s, "select * from tariffs where id=:m for share", m=months
            )
            if not tariff:
                raise Problem("Тариф недоступен.")
            limit = user["devices"] or int(cfg["devices"]) or tariff["devices"]
            if renewal:
                limit = max(limit, sub["devices"] or 0)
            if currency == "RUB" and devices is None:
                limit = plan_limit(
                    tariff, user["devices"], cfg, sub.get("devices") if renewal else 0
                )
            if paid:
                if devices is not None and renewal and devices < (sub["devices"] or 0):
                    raise Problem("Нельзя уменьшить оплаченный лимит.")
                q = quote(
                    tariff, currency, devices if devices is not None else limit, cfg
                )
                limit, amount, base, extra = (
                    q["devices"],
                    q["amount"],
                    q["base_amount"],
                    q["extra_devices"],
                )
            traffic = tariff["traffic"]
            pd = tariff["period_days"]
            pm = tariff["period_months"] or (0 if pd else months)
        offer = await promo.selected(s, uid, lock=True) if paid and months else None
        before = amount
        amount = promo.price(before, offer)
        if amount == before:
            offer = None
        if expected_amount is not None and expected_amount != amount:
            raise Problem("Цена изменилась. Обновите расчёт.")
        if standalone or widget:
            terms = dict(
                uid=uid,
                tariff=months,
                days=pd,
                months=pm,
                devices=limit,
                traffic=traffic,
                amount=amount,
                method=yoo_method,
                version=cfg["offer_version"],
                renewal=renewal,
                promo=offer["code"] if offer else None,
            )
            if review:
                return terms
            if terms != confirmed_terms:
                raise Problem("Условия изменились. Выберите тариф заново.")
            await run(
                s,
                "insert into consents(uid,version,channel) values(:u,:v,:channel)",
                channel="mini" if widget else "web",
                u=uid,
                v="order-v1:" + oid,
            )
        if not squad:
            await inventory(s)
            option = await choose(s, uid)
            if not option:
                raise Problem(WAIT)
            squad = option["id"]
        return await one(
            s,
            """insert into orders(id,uid,months,amount,currency,devices,traffic,squad,remote,status,renewal,email,demo,
        trial,trial_hours,period_days,period_months,extra_devices,base_amount,addon_until,yoo_method,promo_code,discount_pct,discount_amount)
        values(:id,:u,:m,:a,:c,:d,:t,:q,:r,:status,:renew,:email,:demo,:trial,:hours,:pd,:pm,:extra,:base,:addon,:method,:promo,:pct,:discount) returning *""",
            id=oid,
            u=uid,
            m=months,
            a=amount,
            c=currency if paid else "MANUAL",
            demo=testing,
            d=limit,
            t=traffic,
            q=squad,
            r=sub.get("remote"),
            status="pending" if paid else "paid",
            renew=renewal,
            email=email,
            trial=free,
            hours=hours,
            pd=pd,
            pm=pm,
            extra=extra,
            base=base,
            addon=addon_until,
            method=yoo_method,
            promo=offer["code"] if offer else None,
            pct=offer["pct"] if offer else 0,
            discount=before - amount,
        )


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
    if await one(
        s,
        "select 1 from day_targets where uid=:u and state='queued' and target_at is not null",
        u=row["uid"],
    ):
        raise Problem("Дождитесь начисления дней.")
    return await one(
        s,
        "select * from orders where id=:i and status='paid' and delivery in ('waiting','planned') for update",
        i=oid,
    )


async def no_capacity(s, o):
    if o["trial"]:
        await run(
            s,
            "update orders set delivery='void',status='canceled' where id=:id",
            id=o["id"],
        )
        return
    if o["currency"] == "MANUAL" or not await one(
        s, "select 1 from payments where order_id=:i", i=o["id"]
    ):
        raise Problem(WAIT)
    await run(
        s,
        """update orders set delivery='void',refund_requested_at=now()
    where id=:id""",
        id=o["id"],
    )
    msg = f"Не удалось выдать доступ. Заказ <code>{o['id']}</code> передан на возврат."
    await alert(s, "capacity-refund:" + o["id"], msg)
    await notify(s, o["uid"], "capacity-refund:" + o["id"], msg)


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
                or o["addon_until"]
                and datetime.fromisoformat(row["expireAt"]) != o["addon_until"]
            ):
                return await no_capacity(s, o)
            if not live(row):
                await inventory(s)
                slot = await choose(s, uid)
                if not slot:
                    return await no_capacity(s, o)
                await run(
                    s,
                    "update orders set squad=:q,renewal=false where id=:i",
                    q=slot["id"],
                    i=oid,
                )
            now = datetime.now(UTC).replace(microsecond=0)
            start = max(now, datetime.fromisoformat(row["expireAt"])) if row else now
            await run(
                s,
                "update orders set delivery='planned',target_at=:t where id=:i",
                i=oid,
                t=extend(start, o["period_months"])
                + timedelta(days=o["period_days"], hours=o["trial_hours"]),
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
                or row["hwidDeviceLimit"]
                not in (o["devices"] - (o["extra_devices"] or 1), o["devices"])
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
                t.limit_issued(o),
            )
            return
        groups = [x["uuid"] for x in row["activeInternalSquads"]] if row else []
        occupied = live(row)
        if not occupied:
            await inventory(s)
            slot = await choose(s, uid)
            if not slot:
                return await no_capacity(s, o)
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
        if not occupied:
            body["activeInternalSquads"] = groups
        if occupied and (row["hwidDeviceLimit"] or 0) > o["devices"]:
            # A second order may already have added devices before a delayed charge.
            # Do not silently downgrade an active account.
            return await no_capacity(s, o)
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
        await run(
            s,
            "update subscriptions set trial=:trial where uid=:u",
            trial=o["trial"],
            u=uid,
        )
        if o["trial"]:
            await run(s, "update users set trial_used_at=now() where id=:u", u=uid)
        await notify(
            s, uid, "issued:" + oid, t.issued(o, target, preview(), sub["url"])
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
            if changes["blocked"] or live(row):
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
                if not live(row):
                    raise Problem(
                        "Для возобновления требуется новая выдача с проверкой места."
                    )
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
        if row and body:
            await save(s, uid, await rw.write(uid, row["uuid"], **body))
