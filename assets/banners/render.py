"""Rebuild JPGs and contact sheet from unlettered illustrations. Pillow, Segoe UI Black."""

from pathlib import Path
import os
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).parent
FONT = os.getenv("BANNER_FONT", "C:/Windows/Fonts/seguibl.ttf")
SCENES = {
    "main": "ГЛАВНОЕ МЕНЮ",
    "subscription": "МОЯ ПОДПИСКА",
    "plans": "ВЫБОР ТАРИФА",
    "trial": "ПРОБНЫЙ ДОСТУП",
    "renewal": "ПРОДЛЕНИЕ ПОДПИСКИ",
    "devices": "МОИ УСТРОЙСТВА",
    "connect": "УСТАНОВКА VPN",
    "payment": "ОПЛАТА ПОДПИСКИ",
    "success": "ОПЛАТА ПРОШЛА",
    "support": "СЛУЖБА ПОДДЕРЖКИ",
    "maintenance": "ТЕХНИЧЕСКИЕ РАБОТЫ",
    "welcome": "ДОБРО ПОЖАЛОВАТЬ",
}
sheet = Image.new("RGB", (1080, 810), "#080808")
for i, (scene, title) in enumerate(SCENES.items()):
    art = (
        Image.open(ROOT / "source" / (scene + ".png"))
        .convert("RGB")
        .resize((1600, 900), Image.Resampling.LANCZOS)
    )
    if i == 0:
        art.save(ROOT / "hero.jpg", quality=90)
    if scene in {
        "devices",
        "payment",
        "renewal",
        "plans",
        "subscription",
        "maintenance",
    }:
        offset = 135 if scene == "devices" else 80
        art.paste(art.crop((0, 0, 1600 - offset, 900)), (offset, 0))
        art.paste(art.crop((0, 0, 1, 900)).resize((offset, 900)), (0, 0))
    d = ImageDraw.Draw(art)
    # Reproduce the two shapes of the avatar on the dark background.
    d.polygon(
        [
            (100, 82),
            (124, 66),
            (143, 66),
            (125, 124),
            (106, 124),
            (115, 95),
            (103, 101),
        ],
        fill="white",
    )
    d.polygon([(149, 80), (168, 80), (154, 124), (135, 124)], fill="#A5F3D0")
    d.text(
        (177, 82),
        "VPN",
        font=ImageFont.truetype(FONT, 42),
        fill="#ffffff",
        anchor="lt",
    )
    d.rounded_rectangle((101, 275, 219, 284), radius=4, fill="#3259E8")
    d.rounded_rectangle((223, 275, 263, 284), radius=4, fill="#A5F3D0")
    for line, word in enumerate(title.split()):
        size = 128
        while d.textlength(word, font=ImageFont.truetype(FONT, size)) > 635:
            size -= 1
        d.text(
            (96, 432 + line * 44),
            word,
            font=ImageFont.truetype(FONT, size),
            fill="white",
            anchor=["lb", "lt"][line],
        )
    art.save(ROOT / f"{i + 1:02}_{scene}.jpg", quality=94, subsampling=0, optimize=True)
    sheet.paste(
        art.resize((360, 202), Image.Resampling.LANCZOS), (i % 3 * 360, i // 3 * 202)
    )
sheet.save(ROOT / "preview.jpg", quality=95)
