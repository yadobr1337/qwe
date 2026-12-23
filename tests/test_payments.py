import asyncio
from uuid import uuid4

import pytest

from app import payments as pay
from app.db import Problem, one, run, tx

pytestmark = pytest.mark.asyncio


async def seed(currency="RUB"):
    oid = str(uuid4())
    async with tx() as s:
        await run(s, "insert into users(id) values(708)")
        await run(s, "insert into consents(uid,version) values(708,'1')")
        await run(
            s,
            """insert into orders(id,uid,months,amount,currency,devices,email)
             values(:oid,708,1,12345,:c,3,'buyer@example.org')""",
            oid=oid,
            c=currency,
        )
    return oid


async def state(oid):
    async with tx() as s:
        return await one(s, "select * from orders where id=:oid", oid=oid)


async def test_payment_replay_and_refund(pg, monkeypatch):
    oid = await seed()
    pid = str(uuid4())
    rid = str(uuid4())
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "77")
    monkeypatch.setenv("YOOKASSA_TEST", "1")
    monkeypatch.setenv("YOOKASSA_RECEIPTS", "1")
    monkeypatch.setenv("PUBLIC_URL", "https://example.org")
    payment = {
        "id": pid,
        "amount": {"value": "123.45", "currency": "RUB"},
        "recipient": {"account_id": "77"},
        "test": True,
        "metadata": {"order_id": oid},
        "paid": False,
        "status": "pending",
        "confirmation": {"confirmation_url": "https://yoomoney.ru/pay"},
    }
    calls = []

    async def api(path, body=None, key=None):
        if body:
            calls.append(key)
            assert body["receipt"]["customer"]["email"] == "buyer@example.org"
            assert body["capture"] and body["amount"] == payment["amount"]
            if len(calls) == 1:
                raise RuntimeError("interrupted")
        if path == "refunds/" + rid:
            return {
                "id": rid,
                "status": "succeeded",
                "payment_id": pid,
                "amount": payment["amount"],
            }
        return payment

    monkeypatch.setattr(pay, "_api", api)
    with pytest.raises(RuntimeError):
        await pay.check(oid)
    assert await pay.check(oid) == "https://yoomoney.ru/pay"
    assert calls == [oid, oid] and (await state(oid))["email"] is None
    data = {"event": "payment.succeeded", "object": {"id": pid, "paid": True}}
    await pay.hook(data)
    assert (await state(oid))["status"] == "pending"
    payment.update(status="succeeded", paid=True)
    for k, bad in [
        ("test", False),
        ("recipient", {"account_id": "88"}),
        ("amount", {"value": "10.00", "currency": "RUB"}),
        ("metadata", {}),
    ]:
        old = payment[k]
        payment[k] = bad
        with pytest.raises(Problem):
            await pay.hook(data)
        payment[k] = old
    await asyncio.gather(pay.hook(data), pay.hook(data))
    assert (await state(oid))["status"] == "paid"
    refund = {"event": "refund.succeeded", "object": {"id": rid}}
    await asyncio.gather(pay.hook(refund), pay.hook(refund))
    await pay.hook(data)
    row = await state(oid)
    assert (
        row["status"] == "refunded"
        and row["delivery"] == "void"
        and row["refunded"] == 12345
    )


async def test_stars(pg):
    oid = await seed("XTR")
    args = (708, oid, "XTR", 12345)
    assert await pay.stars(*args)
    assert not await pay.stars(709, oid, "XTR", 12345)
    assert not await pay.stars(708, oid, "RUB", 12345)
    assert not await pay.stars(708, oid, "XTR", 10)
    async with tx() as s:
        await run(s, "insert into settings values('maintenance','1')")
    assert not await pay.stars(*args)
    assert await pay.stars(*args, "charge")
    assert await pay.stars(*args, "charge")
    assert not await pay.stars(*args, "different")
    assert await pay.stars(*args, "charge", True)
    assert (await state(oid))["status"] == "refunded"


async def test_expire_without_recreation(pg):
    oid = await seed()
    async with tx() as s:
        await run(s, "update orders set created_at=now()-interval '25 hours'")
    await pay.reconcile()
    assert (await state(oid))["status"] == "canceled"


async def test_shop_origin_and_auth(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from app.web import router

    shop = FastAPI()
    shop.include_router(router)
    monkeypatch.setenv("PUBLIC_URL", "https://example.org")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=shop), base_url="https://example.org"
    ) as client:
        monkeypatch.setenv("YOOKASSA_SHOP_ID", "77")
        monkeypatch.delenv("YOOKASSA_SECRET_KEY", raising=False)
        assert "Продажи пока закрыты" in (await client.get("/shop")).text
        monkeypatch.setenv("YOOKASSA_SECRET_KEY", "test")
        assert "Telegram ID" in (await client.get("/shop")).text
        assert (
            await client.post(
                "/shop/code",
                data={"uid": "708"},
                headers={"Origin": "https://attacker.invalid"},
            )
        ).status_code == 403
        assert (
            "Сеанс истёк"
            in (
                await client.post(
                    "/shop/pay",
                    data={"months": "1"},
                    headers={"Origin": "https://example.org"},
                )
            ).text
        )
        assert "Проверьте историю" in (await client.get("/shop/return")).text
