import asyncio
from datetime import datetime, UTC
import pytest
from app import core as c
from app.db import tx, one, run, Problem


@pytest.fixture
async def panel(pg, monkeypatch):
    state = {}

    async def find(uid, remote=None):
        return state.get(uid)

    async def squads():
        return [dict(uuid="a", name="A", info=dict(membersCount=len(state)))]

    async def write(uid, remote, **body):
        body.pop("activeInternalSquads", None)
        state[uid] = dict(
            **body,
            uuid=str(uid),
            telegramId=uid,
            activeInternalSquads=[{"uuid": "a"}],
            userTraffic={"usedTrafficBytes": 123},
            subscriptionUrl="https://example.org/sub",
        )
        return state[uid]

    for f in (find, squads, write):
        monkeypatch.setattr(c.rw, f.__name__, f)
    await c.refresh_squads()
    async with tx() as s:
        await run(s, "update squads set enabled=true,capacity=1")
        await run(s, "update tariffs set enabled=true,price=9900,stars=80")
    for uid in (1, 2):
        await c.register(uid, "test")
        await c.accept(uid, "1")
    return state


async def test_last_slot(panel):
    results = await asyncio.gather(
        *(c.checkout(uid, 1, "RUB", str(uid)) for uid in (1, 2)), return_exceptions=True
    )
    assert sum(isinstance(x, Problem) for x in results) == 1, results
    assert sum(isinstance(x, dict) for x in results) == 1
    order = next(x for x in results if isinstance(x, dict))
    async with tx() as s:
        await run(s, "update tariffs set price=20000")
    assert (await c.checkout(order["uid"], 1, "RUB", str(order["uid"])))[
        "amount"
    ] == 9900


async def test_offer_maintenance(panel):
    async with tx() as s:
        await run(s, "insert into settings values('offer_version','2')")
    with pytest.raises(Problem):
        await c.checkout(1, 1, "RUB", "a")
    with pytest.raises(Problem):
        await c.accept(1, "1")
    await c.accept(1, "2")
    async with tx() as s:
        await run(s, "insert into settings values('maintenance','1')")
    with pytest.raises(Problem):
        await c.checkout(1, 1, "RUB", "a")


async def test_recovery(panel, monkeypatch):
    order = await c.checkout(1, 1, "XTR", "a")
    async with tx() as s:
        await run(s, "update orders set status='paid',paid_at=now()")
        await run(s, "insert into settings values('paused','1')")
    orig = c.rw.write

    async def lost(*a, **kw):
        await orig(*a, **kw)
        raise TimeoutError

    monkeypatch.setattr(c.rw, "write", lost)
    with pytest.raises(TimeoutError):
        await c.deliver(order["id"])
    expiry = panel[1]["expireAt"]
    monkeypatch.setattr(c.rw, "write", orig)
    await c.deliver(order["id"])
    await c.deliver(order["id"])
    assert panel[1]["expireAt"] == expiry
    assert panel[1]["hwidDeviceLimit"] == 5
    await c.grant(1, 3, "manual")
    assert panel[1]["expireAt"] > expiry
    async with tx() as s:
        assert (await one(s, "select count(*) n from orders where delivery='done'"))[
            "n"
        ] == 2


def test_calendar():
    assert c.extend(datetime(2024, 1, 31, tzinfo=UTC), 1).day == 29
    assert c.extend(datetime(2024, 2, 29, tzinfo=UTC), 12).day == 28


async def test_no_capacity_after_payment(panel):
    order = await c.checkout(1, 1, "RUB", "capacity")
    async with tx() as s:
        await run(s, "update orders set status='paid',paid_at=now()")
        await run(s, "update squads set enabled=false")
    with pytest.raises(Problem):
        await c.deliver(order["id"])
    async with tx() as s:
        assert (await one(s, "select target_at from orders"))["target_at"] is None
        await run(s, "update squads set enabled=true")
    await c.deliver(order["id"])
    assert 1 in panel


async def test_disconnected_panel(panel, monkeypatch):
    async def down(*args):
        raise Problem("offline")

    monkeypatch.setattr(c.rw, "find", down)
    with pytest.raises(Problem):
        await c.checkout(1, 1, "XTR", "down")
    async with tx() as s:
        assert await one(s, "select 1 from orders") is None


async def test_device_precedence_and_expired_subscription(panel):
    await c.modify(1, devices=2)
    await c.grant(1, 1, "first")
    assert panel[1]["hwidDeviceLimit"] == 2
    panel[1]["expireAt"] = "2020-01-01T00:00:00+00:00"
    await c.grant(1, 1, "renew")
    assert datetime.fromisoformat(panel[1]["expireAt"]) > datetime.now(UTC)
