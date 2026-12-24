"""Payment state changes are serialized by the order row, including refunds."""

import asyncio
import re
from urllib.parse import urlsplit

import httpx

from . import yoo
from .config import env, demo, redis
from .db import Problem, alert, many, notify, one, run, settings, tx


def _require(ok):
    if not ok:
        raise Problem("Не удалось подтвердить данные платежа.")


def _money(amount):
    _require(isinstance(amount, dict) and amount.get("currency") == "RUB")
    raw = amount.get("value")
    _require(isinstance(raw, str) and re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}", raw))
    return int(raw.replace(".", ""))


def _id(value):
    _require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value))
    return value


async def _api(path, body=None, key=None):
    _require(not demo())
    store = await yoo.current()
    _require(not (store.test and env("YOOKASSA_CONFIG_KEY")))
    auth = (store.shop, store.secret)
    if not all(auth):
        raise Problem("Оплата временно недоступна.")
    async with httpx.AsyncClient(
        base_url="https://api.yookassa.ru/v3/", auth=auth, timeout=6, trust_env=False
    ) as client:
        for attempt in range(3):
            try:
                response = (
                    await client.post(path, json=body, headers={"Idempotence-Key": key})
                    if body
                    else await client.get(path)
                )
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict):
                    raise RuntimeError("Invalid payment response")
                return result
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500 and exc.response.status_code != 429:
                    raise RuntimeError("Payment API rejected request") from None
            except httpx.TransportError:
                pass
            if attempt < 2:
                await asyncio.sleep(0.3 * 2**attempt)
    raise RuntimeError("Payment API unavailable")


def _body(o, store=None):
    store = store or yoo.legacy()
    amount = {
        "value": f"{o['amount'] // 100}.{o['amount'] % 100:02d}",
        "currency": "RUB",
    }
    description = (
        "1VPN · дополнительные устройства"
        if not o["months"]
        else (
            f"1VPN · подписка на {o['period_days']} дн."
            if o.get("period_days")
            else f"1VPN · подписка на {o.get('period_months') or o['months']} мес."
        )
    )
    origin = env("PUBLIC_URL").rstrip("/")
    _require(origin.startswith("https://"))
    body = {
        "amount": amount,
        "capture": True,
        "description": description,
        "metadata": {"order_id": o["id"]},
        "confirmation": {"type": "redirect", "return_url": origin + "/shop/return"},
    }
    if o.get("widget") and o.get("yoo_method") == "sbp":
        body["confirmation"]["return_url"] = origin + "/mini/sbp-return"
    if o.get("widget") and not o.get("yoo_method"):
        body["confirmation"] = {"type": "embedded"}
    elif o.get("yoo_method"):
        _require(o["yoo_method"] in store.methods)
        body["payment_method_data"] = {"type": o["yoo_method"]}
    if store.receipts:
        _require(o["email"])
        item = {
            "description": description,
            "quantity": "1.00",
            "amount": amount,
            "vat_code": store.vat,
            "payment_mode": env("YOOKASSA_PAYMENT_MODE", "full_payment"),
            "payment_subject": env("YOOKASSA_PAYMENT_SUBJECT", "service"),
        }
        body["receipt"] = {"customer": {"email": o["email"]}, "items": [item]}
        if env("YOOKASSA_TAX_SYSTEM_CODE"):
            body["receipt"]["tax_system_code"] = int(env("YOOKASSA_TAX_SYSTEM_CODE"))
    return body


async def _locked(s, oid):
    return await one(
        s,
        """select *,created_at>now()-interval '30 minutes' and reserve_until>clock_timestamp() as fresh
                        from orders where id=:oid for update""",
        oid=oid,
    )


async def _bind(s, o, pid, url=None):
    await run(
        s,
        """insert into payments(id,order_id,confirmation) values(:pid,:oid,:url)
                on conflict do nothing""",
        pid=pid,
        oid=o["id"],
        url=url,
    )
    return bool(
        await one(
            s,
            "select id from payments where order_id=:oid and id=:pid",
            oid=o["id"],
            pid=pid,
        )
    )


async def _paid(s, o):
    if o["status"] in ("pending", "canceled"):
        duplicate = False
        if o.get("promo_code"):
            # A canceled invoice may settle after a replacement payment.
            await run(
                s, "select pg_advisory_xact_lock(cast(:u as bigint))", u=-o["uid"]
            )
            duplicate = bool(
                await one(
                    s,
                    """select 1 from orders where uid=:u and promo_code=:code
                and status in ('paid','refunded') and id<>:oid""",
                    u=o["uid"],
                    code=o["promo_code"],
                    oid=o["id"],
                )
            )
        await run(
            s,
            """update orders set status='paid',paid_at=now(),delivery='waiting',
                    squad=case when reserve_until<=clock_timestamp() and not renewal then null else squad end,retry_at=now() where id=:oid""",
            oid=o["id"],
        )
        if duplicate:
            await run(
                s,
                "update orders set delivery='void',refund_requested_at=now() where id=:oid",
                oid=o["id"],
            )
            await alert(
                s,
                "promo-replay:" + o["id"],
                f"Повторная оплата с промокодом. Заказ {o['id']} поставлен в очередь возврата.",
            )
            o["status"] = "paid"
            return
        await alert(
            s,
            "paid:" + o["id"],
            f"Оплачен заказ <code>{o['id']}</code> · Telegram {o['uid']}",
        )
        o["status"] = "paid"


async def _refund(s, o, rid, amount):
    _require(0 < amount <= o["amount"] and o["status"] in ("paid", "refunded"))
    oid = o["id"]
    await run(
        s,
        "insert into refunds(id,order_id,amount) values(:rid,:oid,:n) on conflict do nothing",
        rid=rid,
        oid=oid,
        n=amount,
    )
    total = (
        await one(s, "select sum(amount) n from refunds where order_id=:oid", oid=oid)
    )["n"]
    _require(total and total <= o["amount"])
    if total <= o["refunded"]:
        return
    full = total == o["amount"]
    await run(
        s,
        """update orders set refunded=:n,refund_seen_at=now(),status=case when :full then 'refunded' else 'paid' end,
               delivery=case when :full and delivery!='done' then 'void' else delivery end where id=:oid""",
        n=total,
        oid=oid,
        full=full,
    )
    msg = (
        "Полный" if full else "Частичный"
    ) + f" возврат по заказу <code>{oid}</code>."
    await notify(s, o["uid"], "refund:" + rid, msg)
    await alert(
        s, "refund:" + rid, msg + " Проверьте уже выданный доступ и чек возврата."
    )


async def stars(uid, payload, currency, amount, charge=None, refund=False):
    if demo() and charge is None:
        return False
    async with tx() as s:
        o = await _locked(s, payload)
        if (
            not o
            or o["uid"] != uid
            or o["amount"] != amount
            or currency != "XTR"
            or o["currency"] != "XTR"
        ):
            return False
        if charge is None:
            cfg = await settings(s)
            return bool(
                not refund
                and not cfg.get("sales_locked")
                and o["fresh"]
                and o["status"] == "pending"
                and (
                    not o.get("promo_code")
                    or not await one(
                        s,
                        "select 1 from orders where uid=:u and promo_code=:code and status in ('paid','refunded')",
                        u=uid,
                        code=o["promo_code"],
                    )
                )
                and cfg["maintenance"] == "0"
                and cfg["paused"] == "0"
                and await one(
                    s,
                    """select 1 from users u join consents c on c.uid=u.id
                 where u.id=:uid and not blocked and c.version=:v""",
                    uid=uid,
                    v=cfg["offer_version"],
                )
            )
        if not charge or not await _bind(s, o, charge):
            await alert(
                s,
                "duplicate:" + payload,
                f"Дополнительное списание Stars по заказу {payload}. Проверьте возврат.",
            )
            return False
        await _paid(s, o)
        if refund:
            await _refund(s, o, "stars:" + charge, amount)
        return True


async def _apply(p, pid, oid=None, refund=None):
    _require(_id(p.get("id")) == pid)
    store = await yoo.current()
    _require(store.shop and (p.get("recipient") or {}).get("account_id") == store.shop)
    _require(p.get("test") is store.test)
    meta = (p.get("metadata") or {}).get("order_id")
    _require(meta and (oid is None or oid == meta))
    status = p.get("status")
    _require(status in ("pending", "waiting_for_capture", "succeeded", "canceled"))
    url = (
        (p.get("confirmation") or {}).get("confirmation_url")
        if status == "pending"
        else None
    )
    if url:
        _require(urlsplit(url).scheme == "https" and urlsplit(url).hostname)
    async with tx() as s:
        o = await _locked(s, meta)
        _require(
            o and o["currency"] == "RUB" and _money(p.get("amount")) == o["amount"] > 0
        )
        _require(await _bind(s, o, pid, url))
        await run(
            s, "update orders set email=null,checked_at=now() where id=:oid", oid=meta
        )
        if status == "succeeded":
            _require(p.get("paid") is True)
            await _paid(s, o)
            if refund:
                await _refund(s, o, refund["id"], _money(refund.get("amount")))
            if p.get("refunded_amount"):
                total = _money(p["refunded_amount"])
                _require(total <= o["amount"])
                # Catch missed refund events, without fabricating external refund IDs.
                changed = await one(
                    s,
                    """update orders set refunded=:n,refund_seen_at=now(),
                    status=case when amount=:n then 'refunded' else 'paid' end,
                    delivery=case when amount=:n and delivery!='done' then 'void' else delivery end
                    where id=:oid and refunded<:n returning id""",
                    oid=meta,
                    n=total,
                )
                if changed:
                    await alert(
                        s,
                        f"refund-sync:{meta}:{total}",
                        f"ЮKassa подтвердила возврат {meta}. Сверьте чек и доступ.",
                    )
                    await notify(
                        s,
                        o["uid"],
                        f"refund-sync:{meta}:{total}",
                        f"Подтверждён возврат по заказу {meta}.",
                    )
        elif refund:
            raise RuntimeError("Refund arrived before payment confirmation")
        elif status == "canceled" and o["status"] == "pending":
            await run(
                s,
                "update orders set status='canceled',delivery='void' where id=:oid",
                oid=meta,
            )
        elif status == "waiting_for_capture":
            await alert(
                s,
                "capture:" + meta,
                f"Заказ {meta} требует подтверждения списания в ЮKassa.",
            )
        elif status == "pending" and o["status"] == "pending":
            if not o["fresh"]:
                await run(
                    s,
                    "update orders set status='canceled',delivery='void' where id=:id",
                    id=meta,
                )
                await run(
                    s, "update payments set confirmation=null where id=:pid", pid=pid
                )
                return
            return (
                url
                or (
                    await one(
                        s, "select confirmation from payments where id=:pid", pid=pid
                    )
                )["confirmation"]
            )
        await run(s, "update payments set confirmation=null where id=:pid", pid=pid)


async def hook(data):
    _require(isinstance(data, dict) and isinstance(data.get("object"), dict))
    event = data.get("event")
    pid = _id(data["object"].get("id"))
    refund = None
    if event == "refund.succeeded":
        refund = await _api("refunds/" + pid)
        _require(refund.get("id") == pid and refund.get("status") == "succeeded")
        pid = _id(refund.get("payment_id"))
    elif event not in (
        "payment.succeeded",
        "payment.canceled",
        "payment.waiting_for_capture",
    ):
        return
    await _apply(await _api("payments/" + pid), pid, refund=refund)


async def check(order_id):
    async with tx() as s:
        o = await one(
            s,
            """select o.*,p.id pid,exists(select 1 from consents c where c.uid=o.uid and c.version='order-v1:'||o.id and c.channel='mini') widget,o.created_at>now()-interval '23 hours' as recent
             from orders o left join payments p on p.order_id=o.id where o.id=:oid for update of o""",
            oid=order_id,
        )
        if not o or o["currency"] != "RUB" or o["status"] not in ("pending", "paid"):
            return
        if not o["pid"] and not o["recent"]:
            if o["status"] == "pending":
                await run(
                    s,
                    "update orders set status='canceled',delivery='void',email=null where id=:oid",
                    oid=order_id,
                )
                await alert(
                    s,
                    "expired:" + order_id,
                    f"Не получен ID платежа {order_id}. Проверьте операции ЮKassa.",
                )
            return
    if o["pid"]:
        p = await _api("payments/" + _id(o["pid"]))
    else:
        _require(o["status"] == "pending")
        p = await _api("payments", _body(o, await yoo.current()), order_id)
    url = await _apply(p, o["pid"] or _id(p.get("id")), order_id)
    if o["widget"] and not o["yoo_method"]:
        token = (p.get("confirmation") or {}).get("confirmation_token")
        if token and p["status"] == "pending" and not o["pid"]:
            await redis.set("widget:" + str(order_id), token, ex=600)
        return None
    return url


async def capacity_refund():
    # Void delivery before posting. Reuse a single refund key even on lost responses.
    async with tx() as s:
        o = await one(
            s,
            """select o.*,p.id pid from orders o join payments p on p.order_id=o.id
        where o.refund_requested_at is not null and status='paid' and refunded=0 and retry_at<=now()
        order by refund_requested_at limit 1 for update of o skip locked""",
        )
        if not o:
            return
        await run(
            s,
            "update orders set retry_at=now()+interval '10 minutes' where id=:id",
            id=o["id"],
        )
    if o["currency"] == "RUB":
        amount = {
            "value": f"{o['amount'] // 100}.{o['amount'] % 100:02d}",
            "currency": "RUB",
        }
        result = await _api(
            "refunds", {"payment_id": o["pid"], "amount": amount}, "capacity-" + o["id"]
        )
        _require(
            result.get("payment_id") == o["pid"]
            and _money(result.get("amount")) == o["amount"]
        )
        if result.get("status") == "succeeded":
            await hook({"event": "refund.succeeded", "object": {"id": result["id"]}})
        elif result.get("status") != "pending":
            raise Problem("Возврат требует проверки.")
    else:
        from .config import bot

        if await bot.refund_star_payment(
            user_id=o["uid"], telegram_payment_charge_id=o["pid"]
        ):
            await stars(o["uid"], o["id"], "XTR", o["amount"], o["pid"], refund=True)


async def reconcile():
    if demo():
        return
    async with tx() as s:
        await run(
            s,
            """update orders set status='canceled',delivery='void'
             where currency='XTR' and status='pending' and created_at<=now()-interval '30 minutes'""",
        )
        rows = await many(
            s,
            """with due as (
            select id from orders where currency='RUB' and
            ((status='pending' and coalesce(checked_at,created_at)<now()-interval '2 minutes')
             or (status='paid' and coalesce(checked_at,created_at)<now()-interval '24 hours'))
            order by coalesce(checked_at,created_at) limit 30 for update skip locked)
            update orders o set checked_at=now() from due where o.id=due.id returning o.id""",
        )
    limit = asyncio.Semaphore(4)

    async def verify(oid):
        async with limit:
            try:
                await check(oid)
            except Exception:
                async with tx() as s:
                    await alert(
                        s,
                        "check:" + oid,
                        f"Ошибка сверки ЮKassa, заказ <code>{oid}</code>. Повторим автоматически.",
                    )

    await asyncio.gather(*(verify(row["id"]) for row in rows))
    await capacity_refund()
