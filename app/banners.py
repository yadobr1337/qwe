"""Only public illustrations are cached. Never persist QR images or personal URLs."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from io import BytesIO

import qrcode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, FSInputFile, InputMediaPhoto
from .config import bot, redis, env
from . import templates as t

ROOT = Path(__file__).resolve().parents[1] / "assets" / "banners"
FILES = {p.stem[3:]: p for p in ROOT.glob("[0-9][0-9]_*.jpg")}


def scene(action, body):
    if body == t.WAIT:
        return None
    if body.startswith("<b>Технические работы</b>"):
        return "maintenance"
    if body.startswith((t.WELCOME, t.TRIAL_TERMS, t.OFFER, t.NO_OFFER)):
        return "welcome"
    if body.startswith("<b>" + t.HOME_TITLE + "</b>"):
        return "main"
    if body.startswith("<b>Продление"):
        return "renewal"
    if body.startswith(("<b>Моя подписка", "<b>Пробный доступ активирован")):
        return "subscription"
    return {
        "buy": "plans",
        "free": "trial",
        "activate": "trial",
        "sub": "subscription",
        "devices": "devices",
        "unlink": "devices",
        "confirm": "devices",
        "guide": "connect",
        "support": "support",
        "slot": "payment",
        "calc": "payment",
        "order": "payment",
        "trial": "payment",
        "account": "main",
        "history": "payment",
    }.get(action.partition(":")[0], "support")


@lru_cache
def cache_key(scene, bot_id):
    return f"1vpn:art:{bot_id}:{scene}:" + sha256(FILES[scene].read_bytes()).hexdigest()


def private_qr(url):
    stream = BytesIO()
    qrcode.make(url).save(stream, format="PNG")
    return BufferedInputFile(stream.getvalue(), filename="qr.png")


async def photo(uid, body, markup, scene, msg=None, qr=None):
    key = cache_key(scene, bot.id) if scene else None
    cached = await redis.get(key) if key else None
    custom = env("HOME_BANNER_FILE_ID") if scene == "main" else None

    async def send(media):
        if msg:
            return await msg.edit_media(
                media=InputMediaPhoto(media=media, caption=body), reply_markup=markup
            )
        return await bot.send_photo(
            uid, media, caption=body, reply_markup=markup, protect_content=bool(qr)
        )

    try:
        result = await send(qr or custom or cached or FSInputFile(FILES[scene]))
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        if not (cached or custom):
            raise
        result = await send(FSInputFile(FILES[scene]))
    if key and not custom and getattr(result, "photo", None):
        await redis.set(key, result.photo[-1].file_id, ex=60 * 60 * 24 * 90)
    return result
