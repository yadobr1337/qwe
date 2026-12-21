import csv
import io
from datetime import UTC, datetime

import pytest

from app import admin, reports
from app.db import Problem


def test_periods_are_moscow_calendar_days():
    start, end = reports.period("2026-02-01,2026-02-28")
    assert start == datetime(2026, 1, 31, 21, tzinfo=UTC)
    assert end == datetime(2026, 2, 28, 21, tzinfo=UTC)
    with pytest.raises(Problem):
        reports.period("2026-02-02,2026-02-01")


def test_csv_handles_formula_injection_and_unicode():
    data = reports.csv_data([{"name": "  =1+1", "price": -123, "note": "Ю;\nКасса"}])
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))
    assert rows[1] == ["'  =1+1", "-123", "Ю;\nКасса"]


def test_payment_filter():
    assert reports.payment_filter("rub 99,50")[1]["value"] == 9950
    assert reports.payment_filter("xtr 23")[1]["value"] == 23
    assert reports.payment_filter("date 2026-02-01")[1]["start"].hour == 0
    for bad in [
        "rub 1.001",
        "xtr 2.5",
        "user -5",
        "status pending' OR 1=1",
        "date 2026-15-01",
    ]:
        with pytest.raises(Problem):
            reports.payment_filter(bad)


def test_validate_tariff_and_links():
    assert admin.tariff("249.99 100 5 1") == (24999, 100, 5, 1024**3)
    for invalid in ["1 1 0 1", "1.002 1 1 1", "100 120 2 -1"]:
        with pytest.raises(Problem):
            admin.tariff(invalid)
    for bad in [
        "http://t.me/a",
        "javascript:1",
        "https://a@b",
        "https://",
        "https://host/ a",
    ]:
        with pytest.raises(Problem):
            admin.setting("ios", bad)


@pytest.mark.asyncio
async def test_admin_requires_private_chat_and_authorized_id(monkeypatch):
    from aiogram.types import Message

    monkeypatch.setattr(admin, "admins", {123})
    for uid, chat_type in [(456, "private"), (123, "group")]:
        msg = Message.model_validate(
            {
                "message_id": 7,
                "date": 0,
                "chat": {"id": uid, "type": chat_type},
                "from_user": {"id": uid, "first_name": "Admin", "is_bot": False},
                "text": "/admin",
            }
        )
        assert await admin.handle_admin(msg)


@pytest.mark.asyncio
async def test_report_pg_and_maintenance_notifications(pg):
    from app.db import one, run, settings, tx

    async with tx() as s:
        await run(s, "insert into users(id) values(4321)")
        await run(
            s,
            """insert into orders(id,uid,months,amount,currency,devices,status,paid_at,refunded)
        values('sale',4321,1,12500,'RUB',5,'paid',now(),2500),
        ('trial',4321,1,0,'MANUAL',5,'paid',now(),0),
        ('stars',4321,3,200,'XTR',3,'paid',now(),0),
        ('pending',4321,3,9999,'RUB',3,'pending',null,0)""",
        )
        await run(
            s, "insert into refunds(id,order_id,amount) values('partial','sale',1000)"
        )
        rows = await reports.statistics(s, "all")
        report = {r["Показатель"]: r["Значение"] for r in rows}
        assert report["После возвратов, RUB"] == 100
        assert report["Выручка, XTR"] == 200
        assert report["Покупки"] == 2
        assert (await reports.payments(s, "rub 125"))[0]["id"] == "sale"
        await admin.save_setting(s, "notice", "<тест>")
        await admin.save_setting(s, "maintenance", "1")
        await admin.save_setting(s, "maintenance", "1")
        assert (await settings(s))["maintenance"] == "1"
        assert (
            "&lt;тест&gt;" in (await one(s, "select body from notifications"))["body"]
        )
        await admin.save_setting(s, "maintenance", "0")
        assert (await one(s, "select count(*) as n from notifications"))["n"] == 2


@pytest.mark.asyncio
async def test_admin_confirmation_and_tariff_pg(pg, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.db import one, run, tx

    panel = admin.Panel(SimpleNamespace(from_user=SimpleNamespace(id=123)))
    panel.show = AsyncMock()
    monkeypatch.setattr(admin, "redis", AsyncMock())
    monkeypatch.setattr(admin.core, "modify", AsyncMock())
    async with tx() as s:
        await run(s, "insert into users(id) values(4321)")
    await panel.dispatch("block:4321")
    admin.core.modify.assert_not_awaited()
    admin.redis.getdel.side_effect = ["block:4321", None]
    await panel.dispatch("confirm:mock")
    admin.core.modify.assert_awaited_once_with(4321, blocked=True)
    with pytest.raises(Problem):
        await panel.dispatch("confirm:mock")
    await panel.submit("tariff:1", "99,99 100 5 0")
    await panel.dispatch("tariff:1:1")
    async with tx() as s:
        row = await one(s, "select * from tariffs where id=1")
        assert row["enabled"] and row["price"] == 9999
        assert (await one(s, "select count(*) as n from audit"))["n"] >= 3
