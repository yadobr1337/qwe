from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app import admin, ui
from app import templates as t


@pytest.mark.parametrize(
    ("hours", "label", "icon"),
    [
        (24, "1 день", "🟡"),
        (48, "2 дня", "🟡"),
        (72, "3 дня", "🟡"),
        (120, "5 дней", "🟢"),
        (264, "11 дней", "🟢"),
        (504, "21 день", "🟢"),
        (2, "2 часа", "🟡"),
        (0, "Закончилась", "🔴"),
    ],
)
def test_expiration(hours, label, icon):
    now = datetime(2026, 12, 21, tzinfo=UTC)
    sub = dict(
        status="ACTIVE",
        expires_at=now + timedelta(hours=hours),
        devices=3,
        traffic=0,
        url="https://example.org/a?x=1&b=2",
    )
    text = t.subscription(sub, 1, now)
    assert label in text and icon in text and "Трафик пока не использован" in text
    assert ("<blockquote expandable>" in text) == bool(hours)
    assert ("&amp;b=2" in text) == bool(hours)
    assert "1VPN ·" not in text


async def test_device_actions_and_confirmation(monkeypatch):
    device = dict(hwid="private", deviceModel="iPhone 17 Pro", platform="iOS")
    monkeypatch.setattr(
        ui.core,
        "sync",
        AsyncMock(
            return_value=dict(
                status="ACTIVE",
                devices=1,
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        ),
    )
    monkeypatch.setattr(ui.core, "devices", AsyncMock(return_value=[device]))
    monkeypatch.setattr(ui.core, "unlink", AsyncMock())
    body, buttons = await ui.cabinet(123, "devices", True)
    assert "▰" in body and "1 из 1" in body
    assert buttons[0] == ("Увеличить лимит", "slot")
    key = t.token("private")
    assert ("Отвязать iPhone 17 Pro", "unlink:" + key) in buttons
    _, confirm = await ui.cabinet(123, "unlink:" + key, True)
    assert confirm[0][1] == "confirm:" + key
    ui.core.unlink.assert_not_awaited()
    await ui.cabinet(123, "confirm:" + key, True)
    ui.core.unlink.assert_awaited_once_with(123, "private")


def test_admin_identifiers():
    assert {v for _, v in admin.MENU} == {
        "stats:all",
        "ask:find",
        "payments:all:0",
        "tariffs",
        "squads:0",
        "devices",
        "b:menu",
        "maintenance",
        "settings",
        "log:0",
        "home",
    }


def test_layout_and_fallback(monkeypatch):
    from app import keyboards as k

    menu = k.admin(admin.MENU, None).inline_keyboard
    assert [len(row) for row in menu] == [2, 2, 2, 2, 2, 1]
    assert [b.callback_data for row in menu for b in row] == [
        "a:stats:all",
        "a:ask:find",
        "a:payments:all:0",
        "a:tariffs",
        "a:squads:0",
        "a:devices",
        "b:menu",
        "a:log:0",
        "a:settings",
        "a:maintenance",
        "home",
    ]
    user = dict(
        status="ACTIVE", slots=2, expires_at=datetime.now(UTC) + timedelta(days=12)
    )
    body, rows = t.home(122, user, {}, False, False)
    assert "Тестовый режим" not in body and "1VPN" not in body
    grid = k.keyboard(rows).inline_keyboard
    assert [[b.callback_data for b in row] for row in grid] == [
        ["sub"],
        ["buy", "devices"],
        ["history:0", "support"],
    ]
    assert grid[0][0].style == "primary"
    assert (
        k.keyboard([("Удаление", "confirm:test")]).inline_keyboard[0][0].style
        == "danger"
    )
    monkeypatch.setenv("PLAIN_BUTTONS", "1")
    assert all(not b.style for row in k.keyboard(rows).inline_keyboard for b in row)
    assert "от <b>20 ⭐" in t.home_text({"status": None}, False, 20)
    assert "⭐" not in t.home_text({"status": None}, False, None)


async def test_photo_navigation(monkeypatch):
    from app.navigation import fits_caption, show

    monkeypatch.setenv("HOME_BANNER_FILE_ID", "mock")
    assert fits_caption("<b>" + "я" * 1024 + "</b>") and not fits_caption("а" * 1025)
    msg = AsyncMock()
    msg.photo = []
    await show(msg, "test", None, home=True)
    msg.answer_photo.assert_awaited_once()
    await show(msg, "test", None, home=True, edit=True)
    msg.edit_media.assert_awaited_once()
    msg.photo = [object()]
    await show(msg, "test", None, edit=True)
    msg.edit_caption.assert_awaited_once()
    msg.edit_text.assert_not_called()
    await show(msg, "я" * 1025, None, edit=True)
    msg.answer.assert_awaited_once()
    msg.delete.assert_awaited_once()


async def test_admin_totals_and_reminders(pg):
    from types import SimpleNamespace

    from app import campaign
    from app.db import many, run, tx

    async with tx() as s:
        await run(s, "insert into users(id) values(1),(2),(3),(4)")
        await run(s, "insert into squads(id,name) values('abc','demo')")
        for n, h in enumerate([150, 50, 12, -1], 1):
            await run(
                s,
                """insert into subscriptions(uid,remote,squad,status,expires_at,devices,traffic)
            values(:n,:remote,'abc','ACTIVE',now()+:h * interval '1 hour',1,0)""",
                n=n,
                remote=str(n),
                h=h,
            )
        await campaign.reminders(s)
        await campaign.reminders(s)
        rows = await many(s, "select body from notifications order by uid")
        assert len(rows) == 4
        for row, marker in zip(rows, ["🟢", "🟡", "🟡", "🔴"], strict=True):
            assert marker in row["body"] and "1VPN ·" not in row["body"]
    panel = admin.Panel(SimpleNamespace(from_user=SimpleNamespace(id=123)))
    panel.show = AsyncMock()
    await panel.dispatch("menu")
    text = panel.show.await_args.args[0]
    assert "подписок · <b>3" in text and "пользователей · <b>4" in text
    assert "0 ⭐" in text and "0.00 ₽" in text


async def test_help_history_and_guides(pg, monkeypatch):
    from app import core
    from app import keyboards as k
    from app.db import run, tx

    await core.register(123, None)
    await core.accept(123, "1")
    async with tx() as s:
        await run(
            s,
            "insert into orders(id,uid,months,amount,currency,status,devices,traffic) select 'id<'||n,123,1,100,'XTR','pending',1,0 from generate_series(1,6)n",
        )
    body, rows = await ui.history(123, 0)
    assert body.count("Номер для поддержки") == 5 and "id&lt;" in body
    assert ("Ранее ›", "history:1") in rows
    _, platforms = await ui.page(123, "guide", None)
    assert [r[0] for r in platforms[:4]] == ["iPhone", "Android", "Windows", "macOS"]
    for _, action in platforms[:4]:
        body, buttons = await ui.page(123, action, None)
        assert "3. " in body and buttons[-1] == ("‹ Назад", "guide")
    url = "https://example.test/abc"
    assert (
        k.keyboard(k.guide("ios", {"ios": ""}, url))
        .inline_keyboard[0][0]
        .copy_text.text
        == url
    )
    assert "скопируйте" in t.guide("ios", False)


async def test_ignored_callback_is_answered(monkeypatch):
    from aiogram.types import CallbackQuery

    query = CallbackQuery(
        id="cb",
        from_user={"id": 123, "is_bot": False, "first_name": "Demo"},
        chat_instance="demo",
    )
    answer = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    await ui.handle(query)
    answer.assert_awaited_once()


async def test_every_callback_answered_even_on_retry(pg, monkeypatch):
    from aiogram.methods import AnswerCallbackQuery, EditMessageText
    from aiogram.types import Update
    from fakeredis.aioredis import FakeRedis

    from app import main

    sent = []

    async def record(self, method, **kwargs):
        sent.append(method)
        return True

    monkeypatch.setattr(type(main.bot), "__call__", record)
    monkeypatch.setattr(main, "redis", FakeRedis(decode_responses=True))
    user = {"id": 554, "first_name": "Demo", "is_bot": False}
    data = {
        "update_id": 32,
        "callback_query": {
            "id": "a",
            "from": user,
            "chat_instance": "test",
            "data": "home",
            "message": {
                "date": 1,
                "message_id": 1,
                "chat": {"type": "private", "id": 554},
            },
        },
    }
    u = Update.model_validate(data, context={"bot": main.bot})
    await main.process_update(u)
    await main.process_update(u)
    assert [type(x) for x in sent] == [
        AnswerCallbackQuery,
        EditMessageText,
        AnswerCallbackQuery,
    ]


async def test_admin_pages_read_only(pg, monkeypatch):
    monkeypatch.setattr(admin, "redis", AsyncMock())
    from types import SimpleNamespace

    from app.db import run, tx

    async with tx() as s:
        await run(s, "insert into users(id,username) values(3,'<admin>')")
        await run(s, "insert into squads(id,name) values('sq','<server>')")
    p = admin.Panel(SimpleNamespace(from_user=SimpleNamespace(id=123)))
    p.show = AsyncMock()
    for action in (
        "menu",
        "stats:1",
        "payments:all:0",
        "tariffs",
        "devices",
        "settings",
        "maintenance",
        "squads:0",
        "squad:sq",
        "user:3",
        "log:0",
        "ask:find",
        "ask:set:devices",
    ):
        await p.dispatch(action)
        text = p.show.await_args.args[0]
        assert text.startswith("<b>") and "1VPN ·" not in text
        assert "<admin>" not in text and "<server>" not in text


def test_device_bar_and_data():
    assert "▰▱▱" in t.device_list([{"deviceModel": "<iPhone>"}], 0, 3, True)
    assert "&lt;iPhone&gt;" in t.device_list([{"deviceModel": "<iPhone>"}], 0, 1, False)
    assert "Отвяжите" in t.device_list([{}], 0, 1, False)
    assert t.long_date(datetime(2027, 1, 20, 22, tzinfo=UTC)) == "21 января 2027"
    assert "Тестовый режим" not in t.issued(
        dict(currency="XTR", devices=1, renewal=False),
        datetime.now(UTC),
        False,
        "https://example.org/a",
    )


def test_identical_models_keep_individual_callbacks():
    from app import keyboards as k

    phones = [dict(deviceModel="iPhone", hwid=x) for x in ("a-secret", "b-secret")]
    buttons = k.devices(phones, 0, 2, False)
    assert buttons[0][0] != buttons[1][0]
    assert buttons[1][1] == "unlink:" + t.token("b-secret")
    assert "secret" not in t.device_list(phones, 0, 2, False)
    assert "secret" not in str(buttons)
