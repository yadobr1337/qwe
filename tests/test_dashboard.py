"""Disposable PostgreSQL, fake panel and authentication."""

from datetime import datetime, UTC, timedelta
from fastapi import FastAPI
import httpx
import pytest
from app import dashboard as d, core
from app.db import one, run, tx, Problem


@pytest.fixture
async def remote(pg, monkeypatch):
    state = {
        "uuid": "example",
        "telegramId": 7,
        "expireAt": (datetime.now(UTC) + timedelta(days=10)).isoformat(),
        "status": "ACTIVE",
        "activeInternalSquads": [{"uuid": "a"}],
        "hwidDeviceLimit": 1,
        "userTraffic": {"usedTrafficBytes": 0},
        "subscriptionUrl": "https://example.org/sub",
    }

    async def find(uid, remote=None):
        assert uid == 7
        return state

    async def write(uid, remote, **changes):
        state.update(changes)
        return state

    monkeypatch.setattr(core.rw, "find", find)
    monkeypatch.setattr(core.rw, "write", write)
    await core.register(7, "test")
    await core.sync(7)
    return state


async def test_bulk_retry_after_remote_commit(remote, monkeypatch):
    before = datetime.fromisoformat(remote["expireAt"])
    async with tx() as s:
        job = (await d.day_jobs.draft(s, 123, "active", 3, "Компенсация", True))["job"]
        await d.day_jobs.confirm(s, 123, job)
        await d.day_jobs.confirm(s, 123, job)
    original = core.rw.write

    async def timeout(*args, **kw):
        await original(*args, **kw)
        raise Problem("Нет ответа")

    monkeypatch.setattr(core.rw, "write", timeout)
    await d.tick()
    async with tx() as s:
        assert (await one(s, "select state from day_targets where job=:j", j=job))[
            "state"
        ] == "failed"
        await d.act(s, 123, "retry", {"job": job})
    await d.tick()
    await d.tick()
    assert datetime.fromisoformat(remote["expireAt"]) == before + timedelta(days=3)
    async with tx() as s:
        assert (await one(s, "select state from day_targets where job=:j", j=job))[
            "state"
        ] == "done"
        assert (await one(s, "select count(*) n from notifications where uid=7"))[
            "n"
        ] == 1


async def test_ban_and_auto_release(remote):
    async with tx() as s:
        await d.act(s, 123, "ban", {"uid": "7", "hours": "4", "reason": "Проверка"})
    await d.tick()
    assert remote["status"] == "DISABLED"
    async with tx() as s:
        await run(s, "update users set ban_until=now()-interval '1 minute' where id=7")
    await d.tick()
    assert remote["status"] == "ACTIVE"


async def test_pages(remote):
    app = FastAPI()
    app.include_router(d.router)
    app.dependency_overrides[d.admin_uid] = lambda: 123
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://example.org/admin/api/",
    ) as c:
        for page in "overview users card?q=7 jobs log settings tariffs squads broadcasts payments".split():
            response = await c.get(page)
            assert response.status_code == 200, response.text
            assert "example.org/sub" not in response.text
        r = await c.post(
            "tariff",
            json={
                "id": "57",
                "price": "50000",
                "stars": "0",
                "days": "0",
                "months": "6",
                "devices": "1",
                "max_devices": "5",
                "extra_price": "6000",
            },
        )
        assert r.status_code == 200
        r = await c.post(
            "broadcast",
            json={
                "body": "Привет",
                "audience": "trial",
                "buttons": "Тест | https://example.org",
            },
        )
        assert r.status_code == 200
        assert (await c.post("send", json={"job": r.json()["job"]})).status_code == 200
        async with tx() as s:
            await run(s, "insert into settings values('role:123','viewer')")
        assert (
            await c.post("ban", json={"uid": "7", "reason": "test"})
        ).status_code == 403
