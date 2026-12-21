"""Russian copy and presentation helpers. Escape external text at the boundary."""

from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from urllib.parse import urlsplit

from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

MSK = timezone(timedelta(hours=3))
BACK = ("‹ В меню", "home")
SUPPORT = ("🛟 Поддержка", "support")
MENU = [
    ("Выбрать тариф", "buy"),
    ("🔑 Моя подписка", "sub"),
    ("📱 Устройства", "devices"),
    ("📖 Подключение", "guide"),
    ("🧾 История", "history:0"),
    SUPPORT,
]
PLATFORMS = ["iOS", "Android", "Windows", "macOS", "Linux"]
OFFER = "<b>Добро пожаловать в 1VPN</b>\n\nОзнакомьтесь с публичной офертой и примите условия, чтобы продолжить."
NO_SUB = "<b>1VPN  /  Подписка</b>\n\nВыберите срок доступа. После активации здесь появится персональная ссылка для подключения."
GUIDE = "<b>1VPN · Подключение</b>\n\nВыберите платформу. Ссылка для импорта находится в разделе «Моя подписка»."
SUPPORT_TEXT = "<b>1VPN · Поддержка</b>\n\nПо вопросам оплаты укажите номер заказа. Не передавайте ссылку на подписку."
PAY_ERROR = "Не удалось подтвердить заказ. Проверьте подписку и создайте новый счёт."
ERROR = "Сервис временно недоступен. Попробуйте позже."
PERIODS = {0: "Дополнительное устройство", 1: "1 месяц", 3: "3 месяца", 12: "1 год"}
TRIAL_TERMS = """<b>Добро пожаловать в 1VPN</b>
<i>Закрытый тест  ·  Бесплатно</i>

Здесь вы сможете подключить VPN, продлить доступ и управлять устройствами.

<b>Условия тестирования  ·  trial-1</b>

1. Доступ предоставляется приглашённому администратору для проверки подключения, выдачи и продления VPN. Участие бесплатно. Карта не нужна, списаний и автоматического перехода на платный тариф нет.

2. Срок и лимит устройств указаны в заказе. Дополнительное место действует до окончания текущей подписки. Во время испытаний возможны перерывы, сброс данных и досрочное завершение доступа.

3. Используйте сервис только законно. Запрещены спам, атаки на чужие системы и передача персональной ссылки другим лицам. При нарушении доступ может быть приостановлен.

4. Для работы учитываются Telegram ID и имя пользователя, факт принятия условий, заказы, идентификатор VPN, срок, объём трафика и сведения о зарегистрированных устройствах. Данные обрабатываются ботом и панелью VPN для предоставления доступа и устранения ошибок.

Нажимая «Принимаю условия», вы соглашаетесь с правилами теста. Для отказа не активируйте доступ или прекратите использование. Для платных услуг потребуется отдельное согласие."""


def token(value):
    return sha256(value.encode()).hexdigest()[:32]


def accept_key(version):
    return "accept:" + token(version)


def link(url):
    try:
        parts = urlsplit(url)
        return bool(
            url.startswith("https://")
            and parts.hostname
            and not parts.username
            and not any(ch.isspace() or ord(ch) < 32 for ch in url)
        )
    except ValueError:
        return False


def buttons(text):
    rows = []
    for line in text.splitlines():
        label, _, url = map(str.strip, line.partition("|"))
        if (
            not (1 <= len(label) <= 64 and len(url) <= 1024 and link(url))
            or len(rows) >= 8
        ):
            raise ValueError
        rows.append([label, url])
    return rows


def home(uid, user, cfg, admin, trial):
    active = (
        user["status"] == "ACTIVE"
        and user["expires_at"]
        and user["expires_at"] > datetime.now(UTC)
    )
    body = "<b>1VPN  /  Личный кабинет</b>\n\n"
    if active:
        body += (
            f"🟢  <b>Подписка активна</b>\nДо {date(user['expires_at'])}\n"
            f"Лимит устройств · {user['slots'] or '∞'}\n\n"
            "Откройте подписку, чтобы получить ссылку для подключения."
        )
        rows = [("Открыть подписку", "sub"), ("Продлить", "buy"), MENU[2]]
    else:
        body += (
            "<b>Подписка неактивна</b>"
            if user["status"]
            else "<b>Начните с выбора тарифа</b>"
        )
        body += "\nПосле активации вы получите ссылку для подключения VPN."
        rows = [MENU[0], MENU[1], MENU[2]]
    if trial:
        body += "\n\n🧪 <i>Тестовый режим · списаний нет</i>"
    body += f"\n<code>ID {uid}</code>"
    rows.append(MENU[4])
    if any(link(cfg.get(p.lower(), "")) for p in PLATFORMS):
        rows.append(MENU[3])
    if link(cfg.get("support", "")):
        rows.append(SUPPORT)
    if admin:
        rows.append(("⚙️ Администрирование", "a:menu"))
    return body, rows


def keyboard(rows):
    layout = []
    previous = None
    for label, value in rows:
        args = {"url": value} if link(value) else {"callback_data": value}
        if label == "Скопировать ссылку" and link(value) and len(value) <= 256:
            args = {"copy_text": CopyTextButton(text=value)}
        if label in (
            "Открыть подписку",
            "Выбрать тариф",
            "Подключиться",
        ) or value.startswith("accept:"):
            args["style"] = "primary"
        button = InlineKeyboardButton(text=label, **args)
        if (
            (previous, value)
            in {
                ("sub", "devices"),
                ("buy", "devices"),
                ("history:0", "guide"),
                ("history:0", "support"),
            }
            and len(layout[-1]) == 1
            and layout[-1][0].style is None
        ):
            layout[-1].append(button)
        else:
            layout.append([button])
        previous = value
    return InlineKeyboardMarkup(inline_keyboard=layout)


def date(dt):
    return dt.astimezone(MSK).strftime("%d.%m.%Y %H:%M МСК")


def data_size(value):
    return f"{value / 2**30:.1f} ГБ".replace(".", ",")


def device(row):
    return escape(
        " · ".join(
            str(row.get(k) or "")[:45]
            for k in ("deviceModel", "platform", "osVersion")
            if row.get(k)
        )
        or "Без названия"
    )


def subscription(sub, count, now=None):
    until = sub["expires_at"]
    left = max(0, int((until - (now or datetime.now(UTC))).total_seconds()))
    status = (
        {
            "ACTIVE": "🟢 Активна",
            "DISABLED": "Отключена",
            "LIMITED": "Лимит исчерпан",
            "EXPIRED": "Истекла",
        }.get(sub["status"], "Неактивна")
        if left
        else "Истекла"
    )
    body = (
        f"<b>1VPN · Моя подписка</b>\n\n{status}\nДо {date(until)}\n"
        f"Осталось {left // 86400} дн. {left // 3600 % 24} ч. {left // 60 % 60} мин.\n"
        f"Зарегистрировано устройств: {count} из {sub['devices'] or '∞'}\n"
        f"Использовано: {data_size(sub['traffic'])}"
    )
    if left and sub["status"] == "ACTIVE" and sub.get("url"):
        body += "\n\nСсылка для импорта\n<code>" + escape(sub["url"]) + "</code>"
    return body


def order(row):
    def amount(value):
        return f"{value / 100:.2f} ₽" if row["currency"] == "RUB" else f"{value} ⭐"

    status = {
        "pending": "Ожидает оплаты",
        "paid": "Оплачено",
        "canceled": "Отменён",
        "refunded": "Возврат",
    }[row["status"]]
    if row.get("demo"):
        status = "Тест без списания"
    if row["status"] == "paid":
        status += " · " + ("Выдано" if row["delivery"] == "done" else "В обработке")
    refund = f"\nВозвращено {amount(row['refunded'])}" if row["refunded"] else ""
    return (
        f"{date(row['created_at'])} · {PERIODS[row['months']]}\n"
        f"{amount(row['amount'])} · {status}{refund}\n<code>{escape(row['id'])}</code>"
    )
