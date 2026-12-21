import asyncio
from .config import bot, env, validate


async def main():
    validate()
    async with bot:
        await bot.set_webhook(
            env("PUBLIC_URL").rstrip("/") + "/telegram",
            secret_token=env("TELEGRAM_SECRET"),
            allowed_updates=["message", "callback_query", "pre_checkout_query"],
            max_connections=5,
        )


if __name__ == "__main__":
    asyncio.run(main())
