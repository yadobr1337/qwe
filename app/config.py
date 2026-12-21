import os
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from redis.asyncio import Redis


def env(name, default=""):
    return os.getenv(name, default)


admins = {int(i) for i in env("ADMIN_IDS", "").split(",") if i.strip()}
bot = Bot(env("BOT_TOKEN", ""), default=DefaultBotProperties(parse_mode="HTML"))
redis = Redis.from_url(
    env("REDIS_URL", "redis://localhost"),
    decode_responses=True,
    socket_timeout=3,
    socket_connect_timeout=3,
)
