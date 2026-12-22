import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app import poll
from app.templates import home, keyboard


async def test_offset_advances_only_on_commit(monkeypatch):
    a, b = (SimpleNamespace(update_id=n) for n in (71, 72))
    client = AsyncMock()
    client.get_updates.side_effect = [[a, b], [b], asyncio.CancelledError()]
    process = AsyncMock(side_effect=[None, RuntimeError(), None])
    monkeypatch.setattr(poll, "process_update", process)
    monkeypatch.setattr(poll.Path, "touch", lambda self: None)
    monkeypatch.setattr(poll.asyncio, "sleep", AsyncMock())
    with pytest.raises(asyncio.CancelledError):
        await poll.consume(client)
    assert [c.kwargs["offset"] for c in client.get_updates.call_args_list] == [
        None,
        72,
        73,
    ]


def test_closed_home_has_internal_help_without_external_links():
    body, rows = home(1, {"status": None}, {}, True, True)
    assert "списаний нет" in body
    assert ("Помощь", "support") in rows
    assert not any(key.startswith("https:") for _, key in rows)
    assert keyboard(rows).inline_keyboard[0][0].style == "primary"
    url = "https://example.test/a"
    assert (
        keyboard([("Скопировать ссылку", url)]).inline_keyboard[0][0].copy_text.text
        == url
    )
