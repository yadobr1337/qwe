"""Single Telegram consumer. Confirm only after the PostgreSQL transaction commits."""

import asyncio
import logging
from pathlib import Path
from aiogram.exceptions import TelegramRetryAfter
from .config import bot, redis, validate
from .db import engine
from .main import process_update


async def consume(client):
    offset = None
    while True:
        try:
            updates = await client.get_updates(
                offset=offset,
                timeout=20,
                request_timeout=35,
                limit=10,
                allowed_updates=["message", "callback_query", "pre_checkout_query"],
            )
            Path("/tmp/heartbeat").touch()
            for update in updates:
                await process_update(update)
                offset = update.update_id + 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
        except Exception as exc:
            logging.warning("Polling interrupted: %s", type(exc).__name__)
            await asyncio.sleep(2)


async def main():
    validate()
    try:
        async with bot:
            await bot.delete_webhook(drop_pending_updates=False)
            await consume(bot)
    finally:
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
