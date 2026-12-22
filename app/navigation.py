"""Edit existing messages, including optional photo captions."""

import re
from contextlib import suppress
from html import unescape

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InputMediaPhoto

from .config import env


def fits_caption(text):
    visible = unescape(re.sub(r"<[^>]*>", "", text))
    return len(visible.encode("utf-16-le")) <= 2048


async def show(
    msg, body, markup, *, edit=False, home=False, scene=None, qr=None, plain=False
):
    from .banners import photo

    if qr or (scene and env("BOT_BANNERS", "1") == "1" and fits_caption(body)):
        try:
            return await photo(
                msg.chat.id, body, markup, scene, msg if edit else None, qr
            )
        except TelegramBadRequest:
            if edit:
                try:
                    sent = await photo(msg.chat.id, body, markup, scene, None, qr)
                    with suppress(TelegramBadRequest):
                        await msg.delete()
                    return sent
                except TelegramBadRequest:
                    pass
            if qr:
                raise
    if edit and msg.photo and (plain or scene or not fits_caption(body)):
        sent = await msg.answer(
            body, reply_markup=markup, disable_web_page_preview=True
        )
        with suppress(TelegramBadRequest):
            await msg.delete()
        return sent
    banner = env("HOME_BANNER_FILE_ID") if home and fits_caption(body) else ""
    if edit:
        try:
            if msg.photo:
                return await msg.edit_caption(caption=body, reply_markup=markup)
            if banner:
                return await msg.edit_media(
                    media=InputMediaPhoto(media=banner, caption=body),
                    reply_markup=markup,
                )
            return await msg.edit_text(
                body, reply_markup=markup, disable_web_page_preview=True
            )
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
            if not banner or msg.photo:
                raise
            return await msg.edit_text(
                body, reply_markup=markup, disable_web_page_preview=True
            )
    if banner:
        try:
            return await msg.answer_photo(banner, caption=body, reply_markup=markup)
        except TelegramBadRequest:
            pass
    return await msg.answer(body, reply_markup=markup, disable_web_page_preview=True)
