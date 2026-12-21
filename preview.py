"""Local cabinet exercise only. This module is excluded from Docker images."""

import asyncio
import getpass
import logging
import os
import sys
from uuid import uuid5, NAMESPACE_URL
from fakeredis.aioredis import FakeRedis

SQUAD = str(uuid5(NAMESPACE_URL, "1vpn:preview"))


async def main():
    from app import config

    config.redis = FakeRedis(decode_responses=True)
    from app import worker, rw, ui, campaign
    from app.db import tx, one, run

    if not config.preview() or len(config.admins) != 1:
        raise RuntimeError("Only a single demo administrator is supported")
    uid = next(iter(config.admins))

    async def find(user, remote=None):
        assert user == uid
        async with tx() as s:
            item = await one(s, "select * from subscriptions where uid=:u", u=user)
        if item:
            return dict(
                uuid=item["remote"],
                telegramId=user,
                activeInternalSquads=[{"uuid": SQUAD}],
                status=item["status"],
                expireAt=item["expires_at"].isoformat(),
                hwidDeviceLimit=item["devices"],
                userTraffic={"usedTrafficBytes": 0},
                subscriptionUrl="https://preview.invalid/",
            )

    async def write(user, remote, **body):
        item = await find(user) or {}
        item.update(body)
        item.update(
            uuid=str(uuid5(NAMESPACE_URL, f"preview:{user}")),
            telegramId=user,
            activeInternalSquads=[{"uuid": SQUAD}],
            userTraffic={"usedTrafficBytes": 0},
            subscriptionUrl="https://preview.invalid/",
        )
        return item

    async def squads():
        return [
            dict(
                uuid=SQUAD,
                name="Тест · имитация",
                info=dict(membersCount=int(bool(await find(uid)))),
            )
        ]

    async def devices(remote):
        return []

    rw.find, rw.write, rw.squads, rw.devices = find, write, squads, devices
    async with tx() as s:
        await run(
            s,
            "insert into squads(id,name,capacity,enabled) values(:q,'Тест · имитация',1,true) on conflict do nothing",
            q=SQUAD,
        )
    async with config.bot:
        if (await config.bot.get_webhook_info()).url:
            raise RuntimeError("Webhook active")
        me = await config.bot.get_me()
        if await config.bot.get_updates(
            timeout=0,
            limit=1,
            allowed_updates=["message", "callback_query", "pre_checkout_query"],
        ):
            logging.info("Pending update for polling")
        print(f"READY @{me.username} pid={os.getpid()}", flush=True)
        await asyncio.gather(
            ui.dp.start_polling(
                config.bot,
                handle_signals=False,
                allowed_updates=["message", "callback_query", "pre_checkout_query"],
            ),
            worker.loop(worker.fulfillment, 1),
            worker.loop(campaign.tick, 0.5),
        )


if __name__ == "__main__":
    os.environ.update(
        BILLING_MODE="demo",
        LOCAL_PREVIEW="1",
        DATABASE_URL="postgresql+asyncpg://vpn@127.0.0.1:55439/vpn_preview",
    )
    if not os.getenv("BOT_TOKEN"):
        os.environ["BOT_TOKEN"] = (
            getpass.getpass("Bot token: ")
            if sys.stdin.isatty()
            else sys.stdin.readline().strip()
        )
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except Exception as exc:
        print(type(exc).__name__, flush=True)
        raise SystemExit(1) from None
