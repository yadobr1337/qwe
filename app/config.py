import os
import re
from urllib.parse import urlsplit
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from redis.asyncio import Redis


def env(name, default=""):
    return os.getenv(name, default)


admins = {int(i) for i in env("ADMIN_IDS", "").split(",") if i.strip()}


def demo():
    return env("BILLING_MODE", "demo") != "live"


def preview():
    return demo() and env("LOCAL_PREVIEW") == "1"


def validate():
    if env("LOCAL_PREVIEW"):
        raise RuntimeError(
            "Local simulation is only allowed in the separate preview process"
        )
    if env("BILLING_MODE", "demo") not in {"live", "demo"}:
        raise RuntimeError("Invalid BILLING_MODE")
    for key in ("PUBLIC_URL", "REMNAWAVE_URL"):
        url = urlsplit(env(key))
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.path not in ("", "/")
            or url.query
            or url.fragment
        ):
            raise RuntimeError(f"{key} must be an HTTPS origin")
    if not admins or min(admins) < 1 or not env("REMNAWAVE_TOKEN"):
        raise RuntimeError("Set ADMIN_IDS and REMNAWAVE_TOKEN")
    secrets = [env("TELEGRAM_SECRET"), env("YOOKASSA_WEBHOOK_SECRET")]
    if secrets[0] == secrets[1] or not all(
        re.fullmatch(r"[A-Za-z0-9_-]{32,256}", x) for x in secrets
    ):
        raise RuntimeError("Set distinct URL-safe webhook secrets (32-256 characters)")
    for name in ("YOOKASSA_TEST", "YOOKASSA_RECEIPTS"):
        if env(name) not in ("0", "1"):
            raise RuntimeError(f"Set {name} explicitly to 0 or 1")
    if bool(env("YOOKASSA_SHOP_ID")) != bool(env("YOOKASSA_SECRET_KEY")):
        raise RuntimeError("Configure both YooKassa credentials or neither")


bot = Bot(env("BOT_TOKEN", ""), default=DefaultBotProperties(parse_mode="HTML"))
redis = Redis.from_url(
    env("REDIS_URL", "redis://localhost"),
    decode_responses=True,
    socket_timeout=3,
    socket_connect_timeout=3,
)
