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


async def test_shop_buttons(pg, client, monkeypatch):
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
    url = "https://example.org/shop"
    account = (await client.get("/mini/account")).json()
    assert account["shop"] == url and not account["plans"]
    rows = (await ui.page(12, "home", None))[1]
    assert (templates.SHOP_PAY, url) in rows
    assert any(
        b.url == url for row in keyboards.keyboard(rows).inline_keyboard for b in row
    )
    monkeypatch.setenv("SHOP_ORDER_TERMS", "0")
    assert (await client.get("/mini/account")).json()["shop"] is None
    assert url not in dict((await ui.page(12, "home", None))[1]).values()
