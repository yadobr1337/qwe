from types import SimpleNamespace
from unittest.mock import AsyncMock
from PIL import Image
from fakeredis.aioredis import FakeRedis
from app import banners, templates as t, ui, core, rw, dashboard
from app.db import tx, one, run


async def test_gallery_and_cache(monkeypatch):
    cases = [
        ("home", "<b>Личный кабинет</b>", "main"),
        ("sub", t.NO_SUB, "subscription"),
        ("buy", t.TARIFFS, "plans"),
        ("free", t.trial_info(72), "trial"),
        ("buy", "<b>Продление подписки</b>", "renewal"),
        ("devices", "", "devices"),
        ("guide:ios", "", "connect"),
        ("calc:1:0", "", "payment"),
        ("support", "", "support"),
        ("home", t.maintenance(""), "maintenance"),
        ("home", t.WELCOME, "welcome"),
    ]
    assert banners.scene("order", t.WAIT) is None
    assert {v for _, _, v in cases} | {"success"} == set(banners.FILES)
    for action, body, name in cases:
        assert banners.scene(action, body) == name
    store = FakeRedis(decode_responses=True)
    monkeypatch.setattr(banners, "redis", store)
    msg = AsyncMock()
    msg.edit_media.return_value = SimpleNamespace(
        photo=[SimpleNamespace(file_id="telegram-id")]
    )
    for name, file in banners.FILES.items():
        with Image.open(file) as art:
            assert art.size == (1600, 900)
            art.verify()
        await banners.photo(1, "текст", None, name, msg)
        assert msg.edit_media.await_args.kwargs["media"].media.path == file
        await banners.photo(1, "текст", None, name, msg)
        assert msg.edit_media.await_args.kwargs["media"].media == "telegram-id"
        assert banners.cache_key(name, 100) != banners.cache_key(name, 101)
    await banners.photo(
        1, "код", None, None, msg, banners.private_qr("https://example.invalid")
    )
    assert await store.dbsize() == 12


async def test_menu_trial_flags_and_quote(pg, monkeypatch):
    await core.register(777, None)
    await core.accept(777, "1", "web")
    body, buttons = await ui.page(777, "home", None)
    assert ("Попробовать 3 дня", "free") in buttons
    async with tx() as s:
        await run(s, "update users set trial_used_at=now()")
        await run(
            s, "update tariffs set enabled=true, stars=125,period_days=30 where id=1"
        )
        await run(s, "insert into settings(key,value) values('slot_stars','15')")
    _, buttons = await ui.page(777, "home", None)
    assert all(v != "free" for _, v in buttons)
    body, buttons = await ui.page(777, "calc:1:2", None)
    assert "30 дней" in body and "140 ⭐" in body and buttons[0][1].endswith(":2:140")
    async with tx() as s:
        assert not await one(s, "select * from orders")


async def test_node_mapping(pg, monkeypatch):
    group = "11111111-2222-4333-8444-555555555555"
    api = AsyncMock(
        side_effect=[
            {"total": 1, "internalSquads": [{"uuid": group, "name": "A", "info": {}}]},
            {"total": 0, "users": []},
            {
                "squadUuid": group,
                "accessibleNodes": [
                    {"nodeName": "DE", "countryCode": "DE", "activeInbounds": ["one"]},
                    {"nodeName": "OFF", "countryCode": "DE", "activeInbounds": []},
                ],
            },
        ]
    )
    monkeypatch.setattr(rw, "request", api)
    async with tx() as s:
        await dashboard.act(s, 123, "refresh", {})
        q = await one(s, "select * from squads")
        assert (
            not q["enabled"]
            and q["capacity"] == 0
            and q["nodes"] == [{"name": "DE", "country": "DE"}]
        )
    assert all(c.args[0] == "GET" for c in api.await_args_list)
