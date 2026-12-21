from unittest.mock import AsyncMock
import httpx
import pytest
from app import rw
from app.db import Problem


async def test_panel_identity(monkeypatch):
    mock = AsyncMock(return_value=[{"uuid": "abc", "telegramId": 7}])
    monkeypatch.setattr(rw, "request", mock)
    assert (await rw.find(7))["uuid"] == "abc"
    mock.assert_awaited_once_with("GET", "users/by-telegram-id/7")
    mock.return_value *= 2
    with pytest.raises(Problem):
        await rw.find(7)
    mock.return_value = {"uuid": "wrong", "telegramId": 7}
    with pytest.raises(Problem):
        await rw.find(7, "abc")


async def test_outage_and_device_scope(monkeypatch):
    mock = AsyncMock(return_value=None)
    monkeypatch.setattr(rw, "request", mock)
    with pytest.raises(Problem):
        await rw.find(7, "gone")
    with pytest.raises(Problem):
        await rw.devices("gone")
    await rw.unlink("abc", "xyz")
    mock.assert_awaited_with(
        "POST", "hwid/devices/delete", {"userUuid": "abc", "hwid": "xyz"}
    )


async def test_webhooks(pg, monkeypatch):
    from app import main

    token = "a" * 45
    monkeypatch.setenv("TELEGRAM_SECRET", token)
    monkeypatch.setenv("YOOKASSA_WEBHOOK_SECRET", "b" * 45)
    dispatch = AsyncMock()
    monkeypatch.setattr(main.dp, "feed_update", dispatch)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="https://test"
    ) as client:
        for path in ["/telegram", "/yookassa/invalid"]:
            assert (await client.post(path, json={})).status_code == 403
        data = {
            "update_id": 100,
            "message": {
                "message_id": 1,
                "date": 10000,
                "chat": {"type": "private", "id": 123},
                "from": {"id": 123, "is_bot": False, "first_name": "test"},
                "text": "/start",
            },
        }
        for _ in range(2):
            assert (
                await client.post(
                    "/telegram",
                    json=data,
                    headers={"X-Telegram-Bot-Api-Secret-Token": token},
                )
            ).status_code == 200
        assert dispatch.await_count == 1
