from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app import templates as t


def test_subscription_and_version_binding():
    now = datetime.now(UTC)
    body = t.subscription(
        {
            "status": "ACTIVE",
            "devices": 5,
            "expires_at": now + timedelta(hours=25),
            "traffic": 2**30,
            "url": "https://example.test/a?x=1&b=2",
        },
        2,
        now,
    )
    assert "2 из 5" in body and "1 день" in body and "1 ч." not in body
    assert "1,0 ГБ" in body and "&amp;b=2" in body
    assert t.accept_key("1") != t.accept_key("2")
    assert len(t.accept_key("🔒" * 32).encode()) <= 64


def test_buttons_and_untrusted_input():
    assert t.buttons("Помощь | https://example.test") == [
        ["Помощь", "https://example.test"]
    ]
    for text in (
        "Открыть | javascript:alert(1)",
        "ссылка",
        " | https://example.test",
        "Кнопка | https://",
    ):
        with pytest.raises(ValueError):
            t.buttons(text)
    assert "&lt;b&gt;" in t.device({"deviceModel": "<b>", "platform": "iOS"})


@pytest.mark.asyncio
async def test_campaign_confirm_and_cancel(pg, monkeypatch):
    from app import campaign as c
    from app.db import many, one, run, tx

    async with tx() as s:
        await run(s, "INSERT INTO users(id) VALUES (10),(11),(12)")
        await run(s, "UPDATE users SET unreachable=true WHERE id=12")
        await run(
            s,
            """INSERT INTO broadcasts(id,uid,audience,body,kind,buttons,status)
            VALUES ('test',10,'all','hello','text','[]','draft')""",
        )
        await c.start(s, 10, "test")
        await c.start(s, 10, "test")
        assert (
            len(await many(s, "SELECT * FROM notifications WHERE broadcast='test'"))
            == 2
        )
    monkeypatch.setattr(c, "send", AsyncMock())
    await c.deliver()
    c.send.assert_awaited_once()
    async with tx() as s:
        await c.cancel(s, 10, "test")
        assert (await one(s, "SELECT status FROM broadcasts WHERE id='test'"))[
            "status"
        ] == "canceled"
    await c.deliver()
    c.send.assert_awaited_once()
