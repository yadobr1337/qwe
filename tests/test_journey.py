"""Exercise ASGI -> aiogram -> PostgreSQL -> worker without network calls."""

from unittest.mock import AsyncMock
import httpx
from fakeredis.aioredis import FakeRedis
from app import main, worker, rw
from app.db import tx, one, run
from app.templates import accept_key


async def test_stars_journey(pg, monkeypatch):
    sender = {"id": 442, "first_name": "Demo", "is_bot": False}
    chat = {"type": "private", "id": 442}
    monkeypatch.setenv("TELEGRAM_SECRET", "s" * 48)
    monkeypatch.setattr(main, "redis", FakeRedis(decode_responses=True))
    from app import ui

    monkeypatch.setattr(ui, "redis", main.redis)
    outgoing = []

    async def record(self, method, **kwargs):
        outgoing.append(method)
        return True

    monkeypatch.setattr(type(main.bot), "__call__", record)
    monkeypatch.setattr(rw, "find", AsyncMock(return_value=None))
    monkeypatch.setattr(
        rw,
        "squads",
        AsyncMock(
            return_value=[{"uuid": "s", "name": "One", "info": {"membersCount": 0}}]
        ),
    )

    async def create(uid, remote, **body):
        return {
            **body,
            "telegramId": uid,
            "uuid": "r",
            "activeInternalSquads": [{"uuid": "s"}],
            "subscriptionUrl": "https://example.org/vpn",
            "userTraffic": {"usedTrafficBytes": 0},
        }

    monkeypatch.setattr(rw, "write", create)
    async with tx() as s:
        await run(
            s, "insert into squads(id,name,capacity,enabled) values('s','One',1,true)"
        )
        await run(s, "update tariffs set enabled=true,stars=25 where id=1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="https://test",
        headers={"X-Telegram-Bot-Api-Secret-Token": "s" * 48},
    ) as client:
        msg = {"from": sender, "chat": chat, "date": 100000, "message_id": 1}

        async def send(number, **update):
            response = await client.post(
                "/telegram", json={"update_id": number, **update}
            )
            assert response.status_code == 200, response.text
            return response.json()

        async def click(i, data):
            await send(
                i,
                callback_query={
                    "id": str(i),
                    "from": sender,
                    "chat_instance": "test",
                    "message": msg,
                    "data": data,
                },
            )

        start = await send(1, message={**msg, "text": "/start"})
        assert start["method"] == "sendMessage" and start["chat_id"] == 442
        assert "оферт" in start["text"] and not outgoing
        assert start["reply_markup"]["inline_keyboard"][1][0][
            "callback_data"
        ] == accept_key("1")
        assert await send(1, message={**msg, "text": "/start"}) == {"ok": True}
        await click(2, accept_key("1"))
        await click(3, "buy")
        await click(4, outgoing[-1].reply_markup.inline_keyboard[0][0].callback_data)
        assert "Итого" in outgoing[-1].text and "25 ⭐" in outgoing[-1].text
        await click(40, outgoing[-1].reply_markup.inline_keyboard[0][0].callback_data)
        invoice = outgoing[-1]
        assert invoice.currency == "XTR"
        price = {
            "currency": "XTR",
            "total_amount": 25,
            "invoice_payload": invoice.payload,
        }
        await send(5, pre_checkout_query={"id": "pre", "from": sender, **price})
        assert outgoing[-1].ok
        paid = {
            **price,
            "telegram_payment_charge_id": "testcharge",
            "provider_payment_charge_id": "",
        }
        for i in [6, 7]:
            await send(i, message={**msg, "successful_payment": paid})
        await worker.fulfillment()
        await worker.fulfillment()
        async with tx() as s:
            assert (await one(s, "select delivery from orders"))["delivery"] == "done"
            assert (await one(s, "select count(*) n from payments"))["n"] == 1
            assert (await one(s, "select count(*) n from notifications where uid=442"))[
                "n"
            ] == 1
