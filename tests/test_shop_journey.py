import re
import pytest
from cryptography.fernet import Fernet
from app import yoo, dashboard
from unittest.mock import AsyncMock
import httpx
from fakeredis.aioredis import FakeRedis
from app import main, web, payments, core, rw, worker
from app.db import tx, one, run


@pytest.mark.parametrize("method", ["sbp", "bank_card"])
@pytest.mark.parametrize("review", [True, False])
async def test_login_checkout_webhook_retry(pg, monkeypatch, method, review):
    origin = "https://shop.example.org"
    secret = "z" * 40
    for name, value in dict(
        PUBLIC_URL=origin,
        YOOKASSA_TEST="1",
        YOOKASSA_RECEIPTS="0",
        YOOKASSA_SHOP_ID="77",
        YOOKASSA_SECRET_KEY="test",
        YOOKASSA_WEBHOOK_SECRET=secret,
    ).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(web, "redis", FakeRedis(decode_responses=True))
    monkeypatch.setattr(web, "bot", AsyncMock())
    from app import promo, portal_auth

    monkeypatch.setattr(portal_auth, "redis", web.redis)
    await core.register(47, "buyer")
    if review:
        monkeypatch.setenv("REQUIRE_SALES_DOCUMENTS", "1")
        monkeypatch.setenv("SHOP_ORDER_TERMS", "1")
        monkeypatch.setenv("OFFER_URL", "")
    else:
        await core.accept(47, "1")
    async with tx() as s:
        await run(
            s, "insert into squads(id,name,capacity,enabled) values('s','One',1,true)"
        )
        await promo.manage(s, "game", 20)
        await run(s, "update tariffs set enabled=true,price=12900 where id=1")
    monkeypatch.setattr(rw, "find", AsyncMock(return_value=None))
    monkeypatch.setattr(
        rw,
        "squads",
        AsyncMock(
            return_value=[{"uuid": "s", "name": "One", "info": {"membersCount": 0}}]
        ),
    )
    p = {
        "id": "ext",
        "test": True,
        "paid": False,
        "status": "pending",
        "recipient": {"account_id": "77"},
        "confirmation": {"confirmation_url": "https://example.org/pay"},
    }

    async def api(path, body=None, key=None):
        if body:
            assert body["payment_method_data"] == {"type": method}
            assert body["amount"]["value"] == "103.20"
            p.update(amount=body["amount"], metadata=body["metadata"])
        return p

    monkeypatch.setattr(payments, "_api", api)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url=origin,
        headers={"Origin": origin},
    ) as browser:
        entry = await browser.post("/shop/code", data={"uid": "47"})
        challenge = re.search('name="challenge" value="([^"]+)"', entry.text)[1]
        pin = re.search(
            "<code>([0-9]{8})</code>", web.bot.send_message.await_args.args[1]
        )[1]
        data = {"challenge": challenge, "pin": pin}
        page = (await browser.post("/shop/login", data=data)).text
        assert "<h1>Тарифы</h1>" in page and "129.00" in page
        assert page.index('name="promo"') < page.index("Оплатить через ЮKassa")
        picked = {"choice": "1:12900", "method": method, "apply": "1"}
        bad = (
            await browser.post("/shop/pay", data={**picked, "promo": "invalid"})
        ).text
        assert 'role="alert"' in bad and "Оплатить через ЮKassa" in bad
        page = (await browser.post("/shop/pay", data={**picked, "promo": "game"})).text
        assert 'value="1:10320" checked' in page and f'value="{method}" checked' in page
        assert page.index("Скидка учтена") < page.index("Оплатить через ЮKassa")
        assert "недействителен" in (await browser.post("/shop/login", data=data)).text
        form = {"choice": "1:10320", "method": method}
        if review:
            assert "ЮKassa" in (await browser.get("/shop")).text
            page = (await browser.post("/shop/pay", data=form)).text
            assert "103.20" in page and "Проверьте заказ" in page, page
            token = re.search('name="confirm" value="([^"]+)"', page)[1]
            form = {"confirm": token}
            assert "не получено" in (await browser.post("/shop/pay", data=form)).text
            form["accept"] = "1"
            async with tx() as s:
                assert not await one(s, "select 1 from orders")
                await run(s, "update tariffs set traffic=1024 where id=1")
            assert (
                "Условия изменились"
                in (await browser.post("/shop/pay", data=form)).text
            )
            async with tx() as s:
                await run(s, "update tariffs set traffic=0 where id=1")
        response = await browser.post("/shop/pay", data=form)
        assert "https://example.org/pay" in response.text, response.text
        if review:
            async with tx() as s:
                assert await one(
                    s,
                    "select 1 from orders o join consents c on c.uid=o.uid and c.version='order-v1:'||o.id::text and c.channel='web'",
                )
            assert (
                "https://example.org/pay"
                in (await browser.post("/shop/pay", data={"resume": "1"})).text
            )
        assert "Проверяем оплату" in (await browser.get("/shop/return")).text
        p.update(paid=True, status="succeeded")
        for _ in range(2):
            assert (
                await browser.post(
                    "/yookassa/" + secret,
                    json={"object": {"id": "ext"}, "event": "payment.succeeded"},
                )
            ).status_code == 200
        assert "Платёж получен" in (await browser.get("/shop/return")).text
        monkeypatch.setattr(rw, "write", AsyncMock(side_effect=TimeoutError))
        await worker.fulfillment()
        async with tx() as s:
            order = await one(s, "select * from orders")
            assert order["status"] == "paid" and order["delivery"] == "planned"
            await run(s, "update orders set retry_at=now()")
        monkeypatch.setattr(
            rw,
            "write",
            AsyncMock(
                return_value=dict(
                    uuid="r",
                    telegramId=47,
                    expireAt=order["target_at"].isoformat(),
                    status="ACTIVE",
                    activeInternalSquads=[{"uuid": "s"}],
                    userTraffic={"usedTrafficBytes": 0},
                    hwidDeviceLimit=1,
                    subscriptionUrl="https://example.org/sub",
                )
            ),
        )
        await worker.fulfillment()
        async with tx() as s:
            assert (await one(s, "select delivery from orders"))["delivery"] == "done"
            assert (await one(s, "select count(*) n from payments"))["n"] == 1


async def test_store(pg, monkeypatch):
    monkeypatch.setenv("YOOKASSA_CONFIG_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("BILLING_MODE", "demo")
    monkeypatch.setenv("ADMIN_ONLY", "1")
    secret = Fernet.generate_key().decode()
    monkeypatch.setattr(
        yoo,
        "inspect_shop",
        AsyncMock(
            return_value=dict(
                test=False, payment_methods=["sbp"], fiscalization={"enabled": True}
            )
        ),
    )
    async with tx() as s:
        await yoo.save(s, dict(shop="123", secret=secret))
        assert (
            secret
            not in (await one(s, "select credentials from yoo_store"))["credentials"]
        )
        cfg = await yoo.current(s)
        assert cfg.secret == secret and cfg.receipts and cfg.ready
        data = await dashboard.read(s, "settings", 123, "", "", 0, "")
        assert secret not in str(data) and data["yoo"]["methods"] == ["СБП"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="https://example.org"
    ) as client:
        assert "Продажи пока закрыты" in (await client.get("/shop")).text
        assert (await client.post("/shop/pay")).status_code == 403
