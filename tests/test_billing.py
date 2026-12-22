"""PostgreSQL race tests, simulated Remnawave and payment boundaries."""

import asyncio
from datetime import datetime, UTC, timedelta
from unittest.mock import AsyncMock

import pytest

from app import core, payments, rw
from app.db import tx, one, run, Problem


@pytest.fixture
async def pool(pg, monkeypatch):
    state = {}

    async def find(uid, remote=None):
        return state.get(uid)

    async def squads():
        return [dict(uuid="a", name="A", info=dict(membersCount=len(state)))]

    async def write(uid, remote, **body):
        row = state.setdefault(
            uid,
            dict(
                uuid=str(uid),
                telegramId=uid,
                userTraffic={"usedTrafficBytes": 0},
                subscriptionUrl="https://example.org",
            ),
        )
        if "activeInternalSquads" in body:
            body["activeInternalSquads"] = [
                {"uuid": v} for v in body["activeInternalSquads"]
            ]
        row.update(body)
        return row

    for f in (find, squads, write):
        monkeypatch.setattr(rw, f.__name__, f)
    await core.refresh_squads()
    async with tx() as s:
        assert not (await one(s, "select enabled from squads"))["enabled"]
        await run(s, "update squads set capacity=1,enabled=true,priority=2")
        await run(
            s, "update tariffs set price=15000,enabled=true,period_days=30 where id=1"
        )
    for uid in (12, 13):
        await core.register(uid, None)
        await core.accept(uid, "1", "web")
    return state


async def test_trial_race_and_last_slot(pool):
    before = datetime.now(UTC)
    results = await asyncio.gather(
        core.trial(12), core.trial(12), return_exceptions=True
    )
    assert any(isinstance(v, dict) for v in results)
    end = datetime.fromisoformat(pool[12]["expireAt"])
    assert (
        timedelta(hours=72, seconds=-1)
        <= end - before
        <= timedelta(hours=72, seconds=5)
    )
    with pytest.raises(Problem, match="Ожидание"):
        await core.trial(13)
    async with tx() as s:
        assert (await one(s, "select count(*) n from orders"))["n"] == 1
        assert not (await one(s, "select trial_used_at from users where id=13"))[
            "trial_used_at"
        ]
        assert (await one(s, "select priority from squads"))["priority"] == 2
    purchase = await core.checkout(12, 1, "RUB", "renew", devices=2)
    assert purchase["amount"] == 21000
    async with tx() as s:
        await run(s, "update orders set status='paid'")
    await core.deliver(purchase["id"])
    assert datetime.fromisoformat(pool[12]["expireAt"]) == end + timedelta(days=30)
    addon = await core.checkout(12, 0, "RUB", "addon", devices=4)
    assert addon["amount"] == 12000
    async with tx() as s:
        await run(s, "update orders set status='paid'")
    await core.deliver(addon["id"])
    assert datetime.fromisoformat(pool[12]["expireAt"]) == end + timedelta(days=30)
    assert pool[12]["hwidDeviceLimit"] == 4


async def test_late_payment_refund(pool, monkeypatch):
    first = await core.checkout(12, 1, "RUB", "first")
    async with tx() as s:
        await run(s, "update orders set reserve_until=now()-interval '1 minute'")
    await core.checkout(13, 1, "RUB", "second")
    async with tx() as s:
        await payments._bind(s, first, "pid")
        await payments._paid(s, first)
    await core.deliver(first["id"])
    async with tx() as s:
        assert (await one(s, "select refund_requested_at from orders where uid=12"))[
            "refund_requested_at"
        ]
    fake = AsyncMock(
        return_value=dict(
            payment_id="pid",
            amount=dict(value="150.00", currency="RUB"),
            status="pending",
        )
    )
    monkeypatch.setattr(payments, "_api", fake)
    await payments.capacity_refund()
    await payments.capacity_refund()
    assert fake.await_count == 1 and not pool


@pytest.mark.parametrize(
    "price,count,total", [(15000, 2, 21000), (40000, 2, 46000), (70000, 3, 82000)]
)
def test_prices(price, count, total):
    plan = dict(enabled=True, price=price, devices=1, max_devices=10, extra_price=6000)
    assert core.quote(plan, "RUB", count, {})["amount"] == total


async def test_trial_recovery_and_ban(pool, monkeypatch):
    real = rw.write
    monkeypatch.setattr(
        rw, "write", AsyncMock(side_effect=Problem("Панель временно недоступна"))
    )
    with pytest.raises(Problem):
        await core.trial(12)
    async with tx() as s:
        assert not (await one(s, "select trial_used_at from users where id=12"))[
            "trial_used_at"
        ]
        target = (await one(s, "select target_at from orders where uid=12"))[
            "target_at"
        ]
    monkeypatch.setattr(rw, "write", real)
    result = await core.trial(12)
    assert result["expires_at"] == target
    await core.modify(12, blocked=True)
    assert pool[12]["status"] == "DISABLED" and not (await core.sync(12))["url"]
    with pytest.raises(Problem):
        await core.checkout(12, 1, "RUB", "blocked")
    await core.modify(12, blocked=False)
    assert pool[12]["status"] == "ACTIVE"
    with pytest.raises(Problem):
        await core.trial(12)


async def test_paginated_squads(monkeypatch):
    async def api(method, path):
        assert method == "GET"
        if path == "internal-squads":
            return dict(
                total=1,
                internalSquads=[dict(uuid="a", name="A", info=dict(membersCount=2))],
            )
        assert path in ("users?start=0&size=500", "users?start=1&size=500")
        delta = 1 if "start=1" in path else -1
        return dict(
            total=2,
            users=[
                dict(
                    uuid=str(delta),
                    status="DISABLED",
                    activeInternalSquads=[dict(uuid="a")],
                    expireAt=(datetime.now(UTC) + timedelta(days=delta)).isoformat(),
                )
            ],
        )

    monkeypatch.setattr(rw, "request", api)
    assert (await rw.squads())[0]["info"]["activeCount"] == 1


async def test_bot_and_site_trial_race(pool, monkeypatch):
    from app import ui, portal, portal_auth

    monkeypatch.setattr(portal_auth, "identity", AsyncMock(return_value={"uid": 12}))
    responses = await asyncio.gather(
        ui.page(12, "activate", None), portal.trial(None), return_exceptions=True
    )
    assert any(not isinstance(x, Exception) for x in responses)
    async with tx() as s:
        assert (
            await one(
                s, "select count(*) n from orders where trial and delivery='done'"
            )
        )["n"] == 1
        assert (await one(s, "select count(*) n from subscriptions where trial"))[
            "n"
        ] == 1
    assert len(pool) == 1
    assert all(value != "free" for _, value in (await ui.page(12, "home", None))[1])
    assert (await portal.account(12))["trial"] == 0


def test_calendar_boundaries():
    assert core.extend(datetime(2024, 2, 29, tzinfo=UTC), 12) == datetime(
        2025, 2, 28, tzinfo=UTC
    )
    assert core.extend(datetime(2023, 8, 31, tzinfo=UTC), 6) == datetime(
        2024, 2, 29, tzinfo=UTC
    )


async def test_public_telegram_demo(pool, monkeypatch):
    from app import ui, templates as t

    monkeypatch.setenv("BILLING_MODE", "demo")
    monkeypatch.setenv("ADMIN_ONLY", "1")
    monkeypatch.setattr(rw, "devices", AsyncMock(return_value=[]))
    body, rows = await ui.page(12, "home", None)
    assert t.OPEN_TERMS in body and "администратору" not in body
    assert rows[0][1] == t.accept_key("trial-open-1")
    with pytest.raises(Problem):
        await core.trial(12)
    for action in (rows[0][1], "home", "sub"):
        body, rows = await ui.page(12, action, None)
        assert rows[0][1] == "free"
        assert not {"buy", "slot", "a:menu"}.intersection(dict(rows).values())
    for action in ("buy", "slot", "trial:1"):
        assert (await ui.page(12, action, None))[0] == t.NO_SALES
    assert (await ui.page(12, "free", None))[1][0][1] == "activate"
    _, rows = await ui.page(12, "activate", None)
    assert pool[12]["hwidDeviceLimit"] == 1
    assert "buy" not in dict(rows).values()
    with pytest.raises(Problem):
        await ui.page(12, "activate", None)
    async with tx() as s:
        assert not await one(s, "select 1 from payments")
        await run(s, "update users set blocked=true where id=12")
    assert (await ui.page(12, "home", None))[0] == t.BLOCKED
