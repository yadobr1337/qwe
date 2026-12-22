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


async def show(msg, body, markup, *, edit=False, home=False):
    banner = env("HOME_BANNER_FILE_ID") if home and fits_caption(body) else ""
    if edit:
        try:
            if msg.photo:
                if fits_caption(body):
                    return await msg.edit_caption(caption=body, reply_markup=markup)
                # Telegram cannot turn a photo into a long text message in place.
                sent = await msg.answer(
                    body, reply_markup=markup, disable_web_page_preview=True
                )
                with suppress(TelegramBadRequest):
                    await msg.delete()
                return sent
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
