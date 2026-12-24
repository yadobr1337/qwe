import hashlib
import hmac
import json
import time
from urllib.parse import urlencode
from unittest.mock import AsyncMock

import httpx
import pytest
from fakeredis.aioredis import FakeRedis

from app import core, keyboards, main, mini, portal_auth, rw, templates
from app.db import tx, run


def signed(uid=12, age=0):
    fields = {
        "user": json.dumps({"id": uid, "first_name": "Demo"}),
        "auth_date": str(int(time.time()) - age),
        "query_id": "test",
    }
    message = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    key = hmac.digest(b"WebAppData", mini.bot.token.encode(), hashlib.sha256)
    return urlencode(
        dict(fields, hash=hmac.digest(key, message.encode(), "sha256").hex())
    )


@pytest.fixture
async def client(monkeypatch):
    store = FakeRedis(decode_responses=True)
    for mod in (mini, portal_auth):
        monkeypatch.setattr(mod, "redis", store)
    monkeypatch.setenv("ADMIN_ONLY", "1")
    monkeypatch.setenv("BILLING_MODE", "demo")
    monkeypatch.setenv("PUBLIC_URL", "https://example.org")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="https://example.org"
    ) as c:
        yield c
    await store.aclose()


async def test_mini_private(client, monkeypatch):
    btn = keyboards.keyboard([(templates.MINI, "mini:open")]).inline_keyboard[0][0]
    assert btn.web_app.url == "https://example.org/mini" and not btn.callback_data
    page = await client.get("/mini")
    assert (
        page.status_code == 200
        and "frame-ancestors" in page.headers["Content-Security-Policy"]
    )
    assert (await client.get("/mini/static/mini.js")).status_code == 200
    assert (await client.get("/portal/info")).status_code == 404
    assert (await client.get("/mini/account?uid=12")).status_code == 401
    monkeypatch.setattr(mini, "access", AsyncMock(return_value=({}, {})))
    for bad in (
        signed() + "b",
        signed(age=600),
        signed(age=-120),
        signed() + "&user=12",
        "user=1",
    ):
        assert (await client.post("/mini/login", json={"data": bad})).status_code == 401
    raw = signed()
    res = await client.post("/mini/login", json={"data": raw})
    assert res.status_code == 200 and not res.cookies
    assert (await client.post("/mini/login", json={"data": raw})).status_code == 401
    token = res.json()["token"]
    assert await mini.redis.get(mini.session_key(token)) == "12"
    assert (
        await client.get("/mini/qr", headers={"Authorization": "Bearer " + token + "x"})
    ).status_code == 401


async def test_mini_account(pg, client, monkeypatch):
    await core.register(12, "tg_user")
    raw = signed()
    assert (await client.post("/mini/login", json={"data": raw})).status_code == 403
    await core.accept(12, "trial-open-2")
    client.headers["Authorization"] = (
        "Bearer "
        + (await client.post("/mini/login", json={"data": raw})).json()["token"]
    )
    monkeypatch.setattr(rw, "find", AsyncMock(return_value=None))
    from app import promo

    async with tx() as s:
        await promo.manage(s, "testcode", 15)
    assert (
        await client.post("/mini/promo", json={"code": "testcode"})
    ).status_code == 200
    data = (await client.get("/mini/account?uid=99")).json()
    assert data["promo"]["pct"] == 15
    assert "Обработка данных" in (await client.get("/mini/data")).text
    assert "пинг" in (await client.get("/mini/terms")).text
    assert data["uid"] == "12" and data["hours"] == 72 and not data["active"]
    from datetime import UTC, datetime, timedelta

    sub = dict(
        remote="test",
        status="ACTIVE",
        expires_at=datetime.now(UTC) + timedelta(days=2),
        devices=1,
        url="https://example.org/sub",
        trial=True,
    )
    monkeypatch.setattr(core, "sync", AsyncMock(return_value=sub))
    monkeypatch.setattr(
        rw,
        "devices",
        AsyncMock(return_value=[dict(hwid="private", deviceModel="iPhone")]),
    )
    monkeypatch.setattr(rw, "unlink", AsyncMock())
    data = (await client.get("/mini/account")).json()
    assert data["active"] and not data["hours"] and data["url"] == sub["url"]
    assert "private" not in str(data)
    assert (await client.get("/mini/qr")).json()["image"]
    assert (await client.post("/mini/unlink/wrong")).status_code == 409
    assert (
        await client.post("/mini/unlink/" + data["devices"][0]["key"])
    ).status_code == 200
    rw.unlink.assert_awaited_once_with("test", "private")
    async with tx() as s:
        await run(s, "update users set blocked=true where id=12")
    for path in ("account", "qr", "history"):
        assert (await client.get("/mini/" + path)).status_code == 403
    assert (await client.post("/mini/trial")).status_code == 403


@pytest.mark.parametrize("method", ["sbp", "bank_card"])
async def test_shop_buttons(pg, client, monkeypatch, method):
    from app import ui, yoo

    for name, value in {
        "BILLING_MODE": "live",
        "REQUIRE_SALES_DOCUMENTS": "1",
        "SHOP_ORDER_TERMS": "1",
        "OFFER_URL": "",
        "PRIVACY_URL": "",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        yoo, "current", AsyncMock(return_value=yoo.Store("test", "test", test=False))
    )
    monkeypatch.setattr(rw, "find", AsyncMock(return_value=None))
    await core.register(12, "tg_user")
    await core.accept(12, "free-1")
    async with tx() as s:
        await run(s, "update tariffs set enabled=true,price=10000,stars=0 where id=1")
    login = await client.post("/mini/login", json={"data": signed()})
    client.headers["Authorization"] = "Bearer " + login.json()["token"]
    url = "https://example.org/mini?tab=plans"
    account = (await client.get("/mini/account")).json()
    assert account["widget"] and account["plans"][0]["amount"] == 10000
    rows = (await ui.page(12, "home", None))[1]
    assert (templates.SHOP_PAY, "mini:plans") in rows
    assert any(
        b.web_app and b.web_app.url == url
        for row in keyboards.keyboard(rows).inline_keyboard
        for b in row
    )
    monkeypatch.setenv("SHOP_ORDER_TERMS", "0")
    assert not (await client.get("/mini/account")).json()["widget"]
    assert "mini:plans" not in dict((await ui.page(12, "home", None))[1]).values()
    monkeypatch.setenv("SHOP_ORDER_TERMS", "1")
    from app import payments, promo
    from app.db import one
    from datetime import UTC, datetime, timedelta

    monkeypatch.setattr(payments, "redis", mini.redis)
    async with tx() as s:
        await run(
            s, "insert into squads(id,name,capacity,enabled) values('s','One',10,true)"
        )
        await run(
            s, "update tariffs set devices=1,max_devices=5,extra_price=6000 where id=1"
        )
        await promo.manage(s, "GAME", 20)
    await promo.apply(12, "GAME")
    remote = {
        "telegramId": 12,
        "uuid": "r",
        "hwidDeviceLimit": 3,
        "activeInternalSquads": [{"uuid": "s"}],
        "status": "ACTIVE",
        "expireAt": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        "userTraffic": {"usedTrafficBytes": 0},
        "subscriptionUrl": "https://example.org/sub",
    }
    monkeypatch.setattr(rw, "find", AsyncMock(return_value=remote))
    monkeypatch.setattr(rw, "devices", AsyncMock(return_value=[]))
    plans = (await client.get("/mini/account")).json()["plans"]
    assert plans[0]["amount"] == 17600
    page = await mini.portal.panel(12, mini.core.sync(12))
    assert page["devices"] == 3
    from app import web

    assert "176.00" in (await web.catalog(12, "")).body.decode()
    review = (
        await client.post(
            "/mini/review", json={"tariff": 1, "uid": 99, "method": method}
        )
    ).json()
    assert review["amount"] == 17600 and review["devices"] == 3
    data = {"nonce": review["nonce"], "accept": False}
    assert (await client.post("/mini/pay", json=data)).status_code == 409
    data["accept"] = True
    async with tx() as s:
        await run(s, "update tariffs set price=20000 where id=1")
    assert (await client.post("/mini/pay", json=data)).status_code == 409
    async with tx() as s:
        assert not await one(s, "select 1 from orders")
        await run(s, "update tariffs set price=10000 where id=1")
    p = {
        "id": "ext",
        "test": False,
        "paid": False,
        "status": "pending",
        "recipient": {"account_id": "test"},
        "confirmation": {"type": "embedded", "confirmation_token": "ct-test"},
    }

    url = "https://yoomoney.ru/checkout/payments/sbp?orderId=test"
    if method == "sbp":
        p["confirmation"] = {"type": "redirect", "confirmation_url": url}

    async def api(path, body=None, key=None):
        if body:
            if method == "sbp":
                assert body["confirmation"] == {
                    "type": "redirect",
                    "return_url": "https://example.org/mini/sbp-return",
                }
                assert body["payment_method_data"] == {"type": "sbp"}
            else:
                assert (
                    body["confirmation"] == {"type": "embedded"}
                    and "payment_method_data" not in body
                )
            assert body["amount"]["value"] == "176.00"
            p.update(amount=body["amount"], metadata=body["metadata"])
        return p

    monkeypatch.setattr(payments, "_api", api)
    res = await client.post("/mini/pay", json=data)
    assert res.status_code == 200, res.text
    result = res.json()
    field, value = (
        ("sbp_url", url) if method == "sbp" else ("confirmation_token", "ct-test")
    )
    assert result[field] == value
    assert (await client.post("/mini/pay", json=data)).status_code == 409
    assert (await client.post("/mini/payment/wrong")).status_code == 404
    path = "/mini/payment/" + result["id"]
    p.pop("confirmation")
    assert (await client.post(path)).json()[field] == value
    p.update(status="succeeded", paid=True)
    state = (await client.post(path)).json()
    assert state["status"] == "paid" and not state[field]
