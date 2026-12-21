"""Russian copy and presentation helpers. Escape external text at the boundary."""

from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from urllib.parse import urlsplit

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

MSK = timezone(timedelta(hours=3))
BACK = ("‹ В меню", "home")
SUPPORT = ("🛟 Поддержка", "support")
MENU = [
    ("🛒 Купить VPN", "buy"),
    ("👤 Моя подписка", "sub"),
    ("📱 Мои устройства", "devices"),
    ("📖 Инструкция по подключению", "guide"),
    ("💳 История покупок", "history:0"),
    SUPPORT,
]
PLATFORMS = ["iOS", "Android", "Windows", "macOS", "Linux"]
OFFER = "<b>Добро пожаловать в 1VPN</b>\n\nОзнакомьтесь с публичной офертой и примите условия, чтобы продолжить."
NO_SUB = "<b>1VPN · Моя подписка</b>\n\nУ вас ещё нет подписки."
GUIDE = "<b>1VPN · Подключение</b>\n\nВыберите платформу. Ссылка для импорта находится в разделе «Моя подписка»."
SUPPORT_TEXT = "<b>1VPN · Поддержка</b>\n\nПо вопросам оплаты укажите номер заказа. Не передавайте ссылку на подписку."
PAY_ERROR = "Не удалось подтвердить заказ. Проверьте подписку и создайте новый счёт."
ERROR = "Сервис временно недоступен. Попробуйте позже."
PERIODS = {0: "Дополнительное устройство", 1: "1 месяц", 3: "3 месяца", 12: "1 год"}
TRIAL_TERMS = """<b>1VPN · Условия закрытого тестирования</b>
Редакция trial-1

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


def keyboard(rows):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=label,
                    **({"url": value} if link(value) else {"callback_data": value}),
                )
            ]
            for label, value in rows
        ]
    )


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
