from unittest.mock import AsyncMock
import pytest
import httpx
from app import core, ui, main, rw, payments
from app.db import tx, one, run, Problem


async def test_trial_and_device(pg, monkeypatch):
    monkeypatch.setenv("BILLING_MODE", "demo")
    monkeypatch.setenv("OFFER_URL", "")
    state = {}

    async def write(uid, remote, **body):
        state.update(body)
        state.update(
            uuid="abc",
            telegramId=uid,
            activeInternalSquads=[{"uuid": "s"}],
            userTraffic={"usedTrafficBytes": 2},
            subscriptionUrl="https://example.org/a",
        )
        return state

    async def find(uid, remote=None):
        return state or None

    monkeypatch.setattr(rw, "write", write)
    monkeypatch.setattr(rw, "find", find)
    monkeypatch.setattr(
        rw,
        "squads",
        AsyncMock(
            return_value=[
                {
                    "uuid": "s",
                    "name": "One",
                    "info": {"membersCount": len(state) > 0 and 1 or 0},
                }
            ]
        ),
    )
    async with tx() as s:
        await run(
            s, "insert into squads(id,name,capacity,enabled) values('s','One',1,true)"
        )
    for uid in (123, 456):
        await core.register(uid, None)
        await core.accept(uid, "trial-1" if uid == 123 else "trial-open-1")
    with pytest.raises(Problem):
        await core.checkout(456, 1, "DEMO", "a")
    with pytest.raises(Problem):
        await core.checkout(123, 1, "XTR", "a")
    with pytest.raises(Problem):
        await core.checkout(123, 1, "RUB", "a")
    msg = AsyncMock()
    body, buttons = await ui.page(123, "buy", msg)
    assert "списаний" in body
    await ui.page(123, buttons[0][1], msg)
    msg.answer_invoice.assert_not_called()
    async with tx() as s:
        order = await one(s, "select * from orders")
        assert order["demo"] and order["amount"] == 0 and order["devices"] == 1
    await core.deliver(order["id"])
    expiry = state["expireAt"]
    extra = await core.checkout(123, 0, "DEMO", "more")
    await core.deliver(extra["id"])
    await core.deliver(extra["id"])
    assert state["hwidDeviceLimit"] == 2 and state["expireAt"] == expiry
    async with tx() as s:
        assert not await one(s, "select 1 from payments")
        assert not await one(s, "select 1 from orders where currency!='MANUAL'")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="https://example.org"
    ) as client:
        for path in ["/shop", "/shop/pay", "/shop/code"]:
            assert (await client.post(path)).status_code == 403
    assert not await payments.stars(123, "test", "XTR", 1)
    monkeypatch.setenv("BILLING_MODE", "live")
    with pytest.raises(Problem):
        await core.checkout(123, 1, "DEMO", "stale")
    monkeypatch.setenv("OFFER_URL", "https://example.org/offer")
    await core.accept(123, "1")
    with pytest.raises(Problem):
        await core.checkout(123, 0, "XTR", "slot")
    async with tx() as s:
        await run(s, "insert into settings values('slot_stars','17')")
    addon = await core.checkout(123, 0, "XTR", "slot")
    assert addon["amount"] == 17 and addon["status"] == "pending"
    assert await payments.stars(123, addon["id"], "XTR", 17, "stub-charge")
    await core.deliver(addon["id"])
    assert state["hwidDeviceLimit"] == 3 and state["expireAt"] == expiry
