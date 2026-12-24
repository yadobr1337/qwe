"""Telegram keyboards. Values are the original callback identifiers."""

from secrets import token_hex

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)

from . import templates as t
from .config import env

BACK = (t.MENU_BACK, "home")
HELP = (t.HELP, "support")
BUY = (t.BUY, "buy")
SUB = (t.SUB, "sub")
DEVICES = (t.DEVICES, "devices")
GUIDE = (t.GUIDE, "guide")
HISTORY = (t.HISTORY, "history:0")
ADMIN_MENU = list(
    zip(
        t.ADMIN_LABELS,
        (
            "stats:all",
            "ask:find",
            "payments:all:0",
            "tariffs",
            "squads:0",
            "devices",
            "b:menu",
            "log:0",
            "settings",
            "maintenance",
            "home",
        ),
        strict=True,
    )
)


def home_rows(user, admin):
    rows = (
        [(t.CONNECT, "sub"), (t.RENEW, "buy"), DEVICES]
        if t.active(user)
        else [BUY, SUB, DEVICES]
    )
    rows.extend([HISTORY, HELP])
    if admin:
        rows.append((t.ADMIN, "a:menu"))
    return rows


def subscription(sub):
    rows = []
    url = sub.get("url") or ""
    if t.active(sub) and t.link(url):
        rows.append((t.CONNECT, url))
        rows.append((t.QR, "qr"))
        if len(url) <= 256:
            rows.append((t.COPY, url))
    return rows + [(t.RENEW, "buy"), DEVICES, GUIDE, (t.REFRESH, "sub"), BACK]


def devices(devices, start, limit, can_buy):
    rows = []
    if can_buy:
        rows.append((t.LIMIT if len(devices) >= limit else t.ADD, "slot"))
    for i, d in enumerate(devices[start : start + 8], start):
        rows.append(
            (f"{t.UNLINK} {t.device_label(devices, i)}", "unlink:" + t.token(d["hwid"]))
        )
    if start:
        rows.append((t.PREV, f"devices:{start // 8 - 1}"))
    if len(devices) > start + 8:
        rows.append((t.NEXT, f"devices:{start // 8 + 1}"))
    return rows + [(t.BACK, "sub"), BACK]


def history(orders, page, demo):
    rows = [
        (t.INVOICE, "resume:" + o["id"])
        for o in orders[:5]
        if not demo and o["status"] == "pending" and o["currency"] == "XTR"
    ]
    if page:
        rows.append((t.NEWER, f"history:{page - 1}"))
    if len(orders) > 5:
        rows.append((t.OLDER, f"history:{page + 1}"))
    return rows + [BACK]


def platforms(cfg):
    return [
        (v, "guide:" + key) for key, v in t.PLATFORMS.items() if key in t.PLATFORMS
    ] + [(t.BACK, "sub"), BACK]


def guide(key, cfg, url):
    rows = []
    if t.link(url):
        rows.append((t.IMPORT, url) if len(url) <= 256 else (t.CONNECT, url))
    else:
        rows.append(SUB)
    if t.link(cfg.get(key, "")):
        rows.append((t.MORE, cfg[key]))
    return rows + [(t.BACK, "guide")]


def purchase(months, label, demo):
    return label, ("trial" if demo else "order") + f":{months}:{token_hex(12)}"


def tariffs(items, user, cfg, trial):
    rows = []
    for item in items:
        n = item["id"]
        limit = user["devices"] or int(cfg["devices"]) or item["devices"]
        rows.append(
            purchase(n, t.tariff_label(item, limit, trial), True)
            if trial
            else (t.tariff_label(item, item["devices"], False), f"calc:{n}:0")
        )
    return rows + [(t.PROMO, "promo"), BACK]


def admin(items, back):
    rows = [
        (label, code if code in ("b:menu", "home") else "a:" + code)
        for label, code in items
    ]
    if back:
        rows.append((t.BACK, "a:" + back))
    return keyboard(rows, admin_grid=items == ADMIN_MENU)


def keyboard(rows, *, admin_grid=False, broadcast=False):
    layout = []
    plain = env("PLAIN_BUTTONS") == "1"
    styles = "style" in InlineKeyboardButton.model_fields and not plain
    previous = None
    for i, (label, value) in enumerate(rows):
        url = t.link(value)
        args = {"url": value} if url else {"callback_data": value}
        if not broadcast and value in ("mini:open", "mini:plans"):
            args = {
                "web_app": WebAppInfo(
                    url=env("PUBLIC_URL").rstrip("/")
                    + ("/mini?tab=plans" if value == "mini:plans" else "/mini")
                )
            }
        if not broadcast and label in (t.COPY, t.IMPORT) and url and len(value) <= 256:
            args = {"copy_text": CopyTextButton(text=value)}
        danger = value.startswith(("unlink:", "confirm:", "a:block:", "b:stop:")) or (
            value.startswith("a:confirm:") and label == t.BLOCK
        )
        back = label.startswith("‹ ")
        primary = (
            not admin_grid
            and not broadcast
            and not back
            and (
                value.startswith("accept:")
                or (i == 0 and label != t.OFFER_LINK and not value.startswith("guide:"))
            )
        )
        if styles and (danger or primary):
            args["style"] = "danger" if danger else "primary"
        button = InlineKeyboardButton(text=label, **args)
        pair = (
            admin_grid
            and i % 2 == 1
            or (
                not admin_grid
                and not broadcast
                and previous is not None
                and (
                    (previous, value)
                    in {
                        ("buy", "devices"),
                        ("sub", "devices"),
                        ("history:0", "support"),
                        ("guide", "sub"),
                        ("guide", "support"),
                        ("account", "history:0"),
                        ("sub", "free"),
                        ("sub", "home"),
                    }
                    or (label == "+" and layout[-1][0].text == "−")
                    or (value.startswith("guide:") and previous.startswith("guide:"))
                    or (
                        value.startswith("a:")
                        and previous.startswith("a:")
                        and not back
                        and len(label) <= 16
                        and len(layout[-1][0].text) <= 16
                    )
                )
            )
        )
        if (
            pair
            and len(layout[-1]) == 1
            and not getattr(layout[-1][0], "style", None)
            and not danger
        ):
            layout[-1].append(button)
        else:
            layout.append([button])
        previous = value
    return InlineKeyboardMarkup(inline_keyboard=layout)


def user_actions(target, blocked):
    keys = (
        "sync",
        "payments",
        "ask:grant",
        "ask:days",
        "ask:limit",
        "ask:move",
        "ask:note",
        "unblock" if blocked else "block",
    )
    labels = list(t.USER_ACTIONS)
    if not blocked:
        labels[-1] = t.BLOCK
    return [
        (label, f"payments:u{target}:0" if key == "payments" else f"{key}:{target}")
        for label, key in zip(labels, keys, strict=True)
    ]


def stats(spec):
    return [
        (label, "stats:" + key)
        for label, key in zip(t.PERIOD_LABELS, ("1", "7", "30", "all"), strict=True)
    ] + [(t.CHOOSE_PERIOD, "ask:period"), (t.CSV, "statcsv:" + spec)]


def pager(action, page, more):
    return ([(t.PREV, f"{action}:{page - 1}")] if page else []) + (
        [(t.NEXT, f"{action}:{page + 1}")] if more else []
    )


def admin_tariffs(rows):
    buttons = [("Промокоды", "promos:0")]
    for row in rows:
        edit, switch = t.tariff_buttons(row)
        buttons.extend(
            [
                (edit, f"ask:tariff:{row['id']}"),
                (switch, f"tariff:{row['id']}:{int(not row['enabled'])}"),
            ]
        )
    return buttons


def config(section, cfg):
    if section == "settings":
        return [
            ("Оферта · черновик", "legal:offer:0"),
            ("Политика · черновик", "legal:privacy:0"),
        ] + [(label, "ask:set:" + key) for key, label in t.LABELS.items()]
    keys = (
        ["ask:set:devices", "ask:set:slot_stars", "ask:find"]
        if section == "devices"
        else [
            "switch:maintenance:" + str(1 - int(cfg["maintenance"])),
            "switch:paused:" + str(1 - int(cfg["paused"])),
            "ask:set:notice",
        ]
    )
    return list(zip(t.cfg_labels(section, cfg), keys, strict=True))


def menu(user, cfg, admin, eligible):
    rows = [SUB]
    if eligible:
        rows.append((t.trial_label(int(cfg["trial_hours"])), "free"))
    rows.extend(
        [
            (t.RENEW if t.active(user) else "Купить", "buy"),
            DEVICES,
            ("Как подключить", "guide"),
            ("Поддержка", "support"),
            (t.PROMO, "promo"),
            ("Личный кабинет", "account"),
            HISTORY,
        ]
    )
    if t.link(env("PUBLIC_URL")):
        rows.insert(1, (t.MINI, "mini:open"))
    for key, label in (("site_url", "Сайт"), ("channel_url", "Канал")):
        if key == "site_url" and env("ADMIN_ONLY") == "1":
            continue
        if t.link(cfg.get(key, "")):
            rows.append((label, cfg[key]))
    if admin:
        rows.append((t.ADMIN, "a:menu"))
    return rows


def review(plan, count, low, high, total):
    return [
        (f"Оплатить · {total} ⭐", f"order:{plan}:{token_hex(12)}:{count}:{total}"),
        ("−", f"calc:{plan}:{max(low, count - 1)}"),
        ("+", f"calc:{plan}:{min(high, count + 1)}"),
        (t.BACK, "buy" if plan else "devices"),
        BACK,
    ]


def web_admin(link):
    return InlineKeyboardButton(
        text="Открыть в браузере",
        url=link,
        **(
            {"style": "primary"}
            if env("PLAIN_BUTTONS") != "1"
            and "style" in InlineKeyboardButton.model_fields
            else {}
        ),
    )


def promos(rows, start):
    buttons = [("Создать промокод", "ask:promo")]
    buttons.extend(
        (
            ("Отключить " if r["enabled"] else "Включить ") + r["code"],
            f"togglepromo:{r['code']}:{int(not r['enabled'])}",
        )
        for r in rows[:8]
    )
    if start:
        buttons.append(("‹ Предыдущие", f"promos:{start - 8}"))
    if len(rows) > 8:
        buttons.append(("Следующие ›", f"promos:{start + 8}"))
    return buttons
