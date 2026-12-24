"""Russian copy and presentation helpers. Escape external text at the boundary."""

from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from urllib.parse import urlsplit

MINI = "Войти в веб-версию"
MSK = timezone(timedelta(hours=3))
PERIODS = {
    0: "Дополнительное устройство",
    1: "1 месяц",
    3: "3 месяца",
    6: "6 месяцев",
    12: "1 год",
}
TRIAL_TERMS = """<b>Условия тестирования</b>

Тестовый режим · списаний нет

Проверьте маршрут для онлайн-игр через защищённый туннель. Снижение пинга не гарантируется.

<blockquote expandable>Редакция trial-2

1. Доступ предоставляется приглашённому администратору для проверки подключения, выдачи и продления VPN. Участие бесплатно. Карта не нужна, списаний и автоматического перехода на платный тариф нет.

2. Срок и лимит устройств указаны в заказе. Дополнительное место действует до окончания текущей подписки. Во время испытаний возможны перерывы, сброс данных и досрочное завершение доступа.

"""

OPEN_TERMS = """<b>Условия тестирования</b>

Пробный доступ бесплатный. Попробуйте альтернативный маршрут для онлайн-игр через защищённый туннель. Пинг зависит от вашей сети и игрового сервера и может вырасти.

<blockquote expandable>Редакция trial-open-2

1. Пробный доступ можно активировать один раз. Карта не нужна, списаний и автоматического продления нет.

2. Срок и лимит устройств указаны перед активацией. Во время испытаний возможны перерывы, сброс данных и досрочное завершение доступа.

"""

_TEST_RULES = """3. Используйте сервис только законно. Запрещены спам, атаки на чужие системы и передача персональной ссылки другим лицам. При нарушении доступ может быть приостановлен.

4. Для работы учитываются Telegram ID и имя пользователя, факт принятия условий, заказы, идентификатор VPN, срок, объём трафика и сведения о зарегистрированных устройствах. Бот получает ID и имя уже при обращении. Для скидок сохраняются код и история покупок. Подробности — в разделе «Обработка данных».</blockquote>

Нажимая «Принимаю условия», вы соглашаетесь с правилами теста. Для отказа не активируйте доступ или прекратите использование. Платный заказ оформляется отдельно."""
TRIAL_TERMS += _TEST_RULES
OPEN_TERMS += _TEST_RULES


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


LABELS = {
    "support": "Поддержка",
    "offer_url": "Оферта",
    "offer_version": "Версия оферты",
    "ios": "iOS",
    "android": "Android",
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
    "androidtv": "Android TV",
}
PROMPTS = {
    "promo": "Отправьте код и процент через пробел. Допустимы 3–24 латинские буквы, цифры, дефис и подчёркивание. Скидка от 1 до 99%. Каждый аккаунт может использовать код один раз.",
    "find": "Введите Telegram ID, @username или UUID Remnawave.",
    "filter": "Введите фильтр по образцу\n<code>id номер_заказа_или_платежа</code>\n<code>user 12345</code>\n<code>status paid</code> (pending, paid, canceled, refunded)\n<code>rub 299,99</code> или <code>xtr 100</code>\n<code>date 2026-12-01</code> (создание, МСК)",
    "period": "Укажите период включительно, например <code>2026-01-01,2026-02-28</code>.",
    "tariff": "Введите цену в ₽, цену в Stars, устройства и трафик в ГиБ (0 — без лимита). Например <code>299 200 5 0</code>.",
    "squad": "Введите вместимость и приоритет через пробел. Меньший приоритет выбирается первым.",
    "days": "На сколько дней изменить срок? Например 7 или -3.",
    "limit": "Введите индивидуальный лимит устройств от 1 до 1000.",
    "move": "Введите UUID целевого сквада из раздела «Сквады».",
    "note": "Введите персональное уведомление, до 2000 символов.",
    "grant": "Укажите номер тарифа для ручной выдачи (1, 3, 6 или 12).",
}


HOME_TITLE = "Личный кабинет"
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
PLATFORMS = {
    "ios": "iPhone",
    "android": "Android",
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
}
BACK = "‹ Назад"
MENU_BACK = "‹ В меню"
COPY = "Скопировать ссылку"
IMPORT = "Скопировать для импорта"
CONNECT = "Подключиться"
BUY = "Выбрать тариф"
RENEW = "Продлить"
DEVICES = "Устройства"
HISTORY = "История"
HELP = "Помощь"
ADMIN = "Администрирование"
GUIDE = "Инструкция"
SUB = "Моя подписка"
REFRESH = "Обновить"
ACCEPT = "Принимаю условия"
OFFER_LINK = "Публичная оферта"
OFFER = "<b>Условия подключения</b>\n\nПрочитайте публичную оферту перед подключением."
EMPTY_SUB = "<b>Моя подписка</b>\n\nПодписки пока нет.\n\n"
NO_SUB = (
    EMPTY_SUB + "Выберите тариф. После активации здесь появится ссылка для подключения."
)
NO_OFFER = "<b>Условия подключения</b>\n\nОферта недоступна.\n\nПопробуйте позже или откройте помощь."
GUIDE_TEXT = (
    "<b>Инструкция</b>\n\nВыберите устройство, на котором хотите подключить VPN."
)
MISSING = "<b>Инструкция</b>\n\nСсылка недоступна.\n\nВыберите свою платформу ещё раз."
HELP_TEXT = (
    "<b>Помощь</b>\n\nДля подключения откройте инструкцию и выберите устройство."
)
HELP_CONTACT = "\n\nПо вопросам оплаты укажите номер из истории. Не отправляйте ссылку на подписку."
WRITE_SUPPORT = "Написать в поддержку"
BLOCKED = "<b>Доступ ограничен</b>\n\nОткройте помощь, чтобы проверить способы связи."
NO_SALES = "<b>Тарифы</b>\n\nПокупки пока недоступны. Вернитесь в меню, чтобы проверить доступ."
TRIAL_HINT = "Выберите пробный доступ, чтобы начать."
NO_TRIAL = "Пробный доступ сейчас недоступен. Покупки пока отключены."
PAY_ERROR = "Не удалось подтвердить оплату. Проверьте историю перед повторной попыткой."
ERROR = "<b>Сервис недоступен</b>\n\nНе удалось загрузить данные. Попробуйте ещё раз через минуту.\n\nЕсли вы уже оплатили заказ, сначала проверьте историю."
TRIAL = "<blockquote>Тестовый режим · списаний нет</blockquote>"
PREVIEW = (
    "<blockquote>Тестовый режим · подключение имитируется, списаний нет</blockquote>"
)
NEW_ORDER = "<b>Заказ принят</b>\n\nТестовый режим · списаний нет.\n\nДождитесь уведомления о выдаче. Статус можно проверить в разделе «Моя подписка»."
NO_TARIFFS = "<b>Тарифы</b>\n\nДоступных тарифов пока нет.\n\nВернитесь в меню и попробуйте позже."
TARIFFS = "<b>Тарифы</b>\n\nРазовая оплата в Telegram Stars.\n\nВыберите срок подписки."
TRIAL_TARIFFS = (
    "<b>Тарифы</b>\n\nТестовый режим · без списаний.\n\nВыберите срок подписки."
)
SLOT = "<b>Дополнительное устройство</b>\n\nЛимит увеличится на <b>1</b> до конца подписки.\n\nПодтвердите добавление. Дата окончания останется прежней."
TRIAL_BUTTON = "Добавить без списания"
INVOICE = "Открыть счёт"
NEWER = "‹ Новее"
OLDER = "Ранее ›"
NEXT = "Далее ›"
PREV = "‹ Ранее"
LIMIT = "Увеличить лимит"
ADD = "Добавить устройство"
UNLINK = "Отвязать"
CONFIRM_UNLINK = "Да, отвязать"
UNKNOWN = "нет данных"
ADMIN_LABELS = (
    "Статистика",
    "Пользователи",
    "Платежи",
    "Тарифы",
    "Сквады",
    "Устройства",
    "Рассылка",
    "Журнал",
    "Настройки",
    "Техрежим",
    "‹ Личный кабинет",
)


def date(dt):
    return dt.astimezone(MSK).strftime("%d.%m.%Y %H:%M МСК")


def long_date(dt):
    d = dt.astimezone(MSK)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def quantity(n, forms):
    i = (
        2
        if 11 <= n % 100 <= 14
        else 0
        if n % 10 == 1
        else 1
        if n % 10 in (2, 3, 4)
        else 2
    )
    return f"{n} {forms[i]}"


def remaining(seconds):
    if seconds < 60:
        return "Осталось меньше минуты"
    if seconds >= 86400:
        n, forms = seconds // 86400, ("день", "дня", "дней")
    elif seconds >= 3600:
        n, forms = seconds // 3600, ("час", "часа", "часов")
    else:
        n, forms = seconds // 60, ("минута", "минуты", "минут")
    verb = "Осталось"
    if n % 10 == 1 and n % 100 != 11:
        verb = "Осталась" if seconds < 3600 else "Остался"
    return f"{verb} <b>{quantity(n, forms)}</b>"


def data_size(value):
    for base, unit in [(2**30, "ГБ"), (2**20, "МБ"), (2**10, "КБ")]:
        if value >= base:
            return f"{value / base:.1f} {unit}".replace(".", ",")
    return f"{value} Б"


def active(sub, now=None):
    return bool(
        sub.get("status") == "ACTIVE"
        and sub.get("expires_at")
        and sub["expires_at"] > (now or datetime.now(UTC))
    )


def status(sub, now):
    if sub["status"] == "EXPIRED" or (
        sub.get("expires_at") and sub["expires_at"] <= now
    ):
        return "🔴 <b>Закончилась</b>"
    if active(sub, now):
        if sub["expires_at"] - now <= timedelta(days=3):
            return "🟡 <b>Скоро закончится</b>"
        return "🟢 <b>Подписка активна</b>"
    return {"DISABLED": "Подписка отключена", "LIMITED": "Лимит трафика исчерпан"}.get(
        sub["status"], "Подписка неактивна"
    )


def home_text(user, trial, minimum=None, hint=None):
    now = datetime.now(UTC)
    lines = [f"<b>{HOME_TITLE}</b>"]
    if user.get("status"):
        lines.append(status(user, now))
        if user.get("expires_at"):
            prefix = "Действует до" if active(user, now) else "Дата окончания"
            lines.append(
                f"{prefix} <b>{long_date(user['expires_at'])}</b>\nЛимит устройств · <b>{user.get('slots') or '∞'}</b>"
            )
        lines.append(
            "Откройте подписку, чтобы получить ссылку для подключения."
            if active(user, now)
            else "Откройте подписку, чтобы проверить доступ и срок действия."
        )
    else:
        lines.append("Подписки пока нет.")
        intro = "VPN для телефона и компьютера. Здесь вы получите ссылку и сможете управлять устройствами."
        if minimum and not trial:
            intro += f"\nСтоимость от <b>{minimum} ⭐</b>."
        lines.extend([intro, hint or "Выберите тариф, чтобы начать."])
    if trial:
        lines.append(TRIAL)
    return "\n\n".join(lines)


def subscription(sub, count, now=None):
    now = now or datetime.now(UTC)
    until = sub["expires_at"]
    valid = active(sub, now)
    data = [
        ("Действует до " if valid else "Дата окончания · ")
        + f"<b>{long_date(until)}, {until.astimezone(MSK):%H:%M} МСК</b>"
    ]
    if valid:
        data.append(remaining(int((until - now).total_seconds())))
    data.append(
        "Трафик пока не использован"
        if not sub["traffic"]
        else f"Использовано <b>{data_size(sub['traffic'])}</b>"
    )
    data.append(
        f"Устройства · <b>{count} из {sub['devices'] or '∞'}</b>"
        if isinstance(count, int)
        else "Устройства · данные недоступны"
    )
    blocks = ["<b>Моя подписка</b>", status(sub, now), "\n".join(data)]
    url = sub.get("url") or ""
    if valid and link(url):
        blocks.extend(
            [
                f"<blockquote expandable>Ссылка для подключения\nНе передавайте её другим.\n\n<code>{escape(url)}</code></blockquote>",
                "Скопируйте ссылку для Happ или откройте инструкцию.",
            ]
        )
    elif valid:
        blocks.append("Ссылка недоступна. Обновите данные позже.")
    else:
        blocks.append("Проверьте доступные тарифы или откройте помощь.")
    return "\n\n".join(blocks)


def device_name(row):
    return (
        " ".join(
            str(row.get("deviceModel") or row.get("platform") or "Устройство").split()
        )[:40]
        or "Устройство"
    )


def device_label(devices, index):
    name = device_name(devices[index])
    if sum(device_name(d) == name for d in devices) > 1:
        return f"{name} · {token(devices[index]['hwid'])[:4].upper()}"
    return name


def device(row, label=None):
    parts = [label or device_name(row)]
    if row.get("deviceModel") and row.get("platform"):
        parts.append(str(row["platform"])[:25])
    if row.get("osVersion"):
        parts.append(str(row["osVersion"])[:20])
    return escape(" · ".join(parts))


def device_list(devices, start, limit, can_buy):
    n = len(devices)
    full = bool(limit and n >= limit)
    size = min(limit or 0, 10)
    filled = min(size, (size * n + limit - 1) // limit if limit else 0)
    if limit and not full:
        filled = min(filled, size - 1)
    bar = "▰" * filled + "▱" * (size - filled)
    heading = (
        "Лимит исчерпан"
        if full
        else "Устройства зарегистрированы"
        if n
        else "Устройств пока нет"
    )
    items = "\n".join(
        device(d, device_label(devices, i))
        for i, d in enumerate(devices[start : start + 8], start)
    )
    if full:
        hint = (
            "Увеличьте лимит или отвяжите старое устройство."
            if can_buy
            else "Отвяжите старое устройство, чтобы освободить место."
        )
    else:
        hint = "Для подключения импортируйте ссылку из подписки на новом устройстве."
    return "\n\n".join(
        filter(
            None,
            [
                "<b>Устройства</b>",
                heading,
                f"{bar} <b>{n} из {limit or '∞'}</b>".strip(),
                items,
                hint,
            ],
        )
    )


def unlink_text(row, label=None):
    return f"<b>Отвязка устройства</b>\n\n{device(row, label)}\n\nОсвободится одно место. Подтвердите отвязку или вернитесь назад."


def order(row):
    def amount(value):
        return (
            f"{value / 100:.2f} ₽".replace(".", ",")
            if row["currency"] == "RUB"
            else f"{value} ⭐"
        )

    state = {
        "pending": "Ожидает оплаты",
        "paid": "Оплачено",
        "canceled": "Отменён",
        "refunded": "Возврат",
    }[row["status"]]
    if row["status"] == "paid" and row["delivery"] != "done":
        state = "В обработке"
    price = "Без списания" if row.get("demo") else amount(row["amount"])
    if row.get("demo") and row["delivery"] == "done":
        state = "Выдано"
    if row["refunded"]:
        state += f" · Возврат {amount(row['refunded'])}"
    return (
        f"{long_date(row['created_at'])} · {term(row)} · {price} · <b>{state}</b>\n"
        f"<blockquote expandable>Номер для поддержки\n<code>{escape(row['id'])}</code></blockquote>"
    )


def history(rows):
    return "<b>История покупок</b>\n\n" + (
        "\n\n".join(map(order, rows)) or "Покупок пока нет."
    )


def guide(key, has_link):
    platform = PLATFORMS[key]
    action = (
        "Нажмите «Скопировать для импорта»."
        if has_link
        else "Откройте активную подписку и скопируйте ссылку."
    )
    return (
        f"<b>Инструкция для {platform}</b>\n\nПодключение через Happ\n\n"
        f"1. {action}\n2. Откройте Happ и добавьте подписку из буфера обмена через «+».\n"
        "3. Выберите «Германия · TLS» и включите VPN.\n\n"
        "<blockquote>Если подписка уже есть, обновите её вместо повторного добавления.</blockquote>"
    )


def maintenance(notice):
    return f"<b>Технические работы</b>\n\nСервис временно недоступен.\n\n<blockquote expandable>{escape(notice)}</blockquote>\n\nОбновите данные позже."


def failure(reason):
    return f"<b>Действие не выполнено</b>\n\n{escape(str(reason))}\n\nВернитесь в меню и проверьте данные перед повтором."


def dashboard(rows):
    v = {r["Показатель"]: r["Значение"] for r in rows}
    return (
        "<b>Администрирование</b>\n\nСегодня · МСК\n\n"
        f"Активных подписок · <b>{v['Активны сейчас']}</b>\nНовых пользователей · <b>{v['Новые за период']}</b>\n"
        f"Выручка · <b>{v['Выручка, XTR']:.0f} ⭐</b> · <b>{v['Выручка, RUB']:.2f} ₽</b>\n\nВыберите раздел."
    )


def issued(order, target, simulated, url):
    title = (
        "Пробный доступ активирован"
        if order.get("trial")
        else "Подписка продлена"
        if order["renewal"]
        else "Подписка активирована"
    )
    state = (
        "Тестовый режим · списаний нет"
        if order.get("demo")
        else "Оплата прошла"
        if order["currency"] != "MANUAL"
        else "Доступ выдан"
    )
    hint = (
        "Подключение имитируется."
        if simulated
        else "Откройте /start → «Моя подписка», чтобы получить ссылку."
    )
    return f"<b>{title}</b>\n\n{state}\n\nДействует до <b>{long_date(target)}</b>\nЛимит устройств · <b>{order['devices']}</b>\n\n{hint}"


def limit_issued(order):
    state = (
        "Оплата прошла" if order.get("currency") in ("RUB", "XTR") else "Лимит увеличен"
    )
    return f"<b>{state}</b>\n\nУстройств · <b>{order['devices']}</b>\nСрок подписки не изменился.\n\nДобавьте устройство по ссылке из подписки."


REMINDER_ACTIVE = "<b>Срок подписки</b>\n\n"
REMINDER_END = "<b>Подписка закончилась</b>\n\n🔴 Срок истёк"
REMINDER_DAY = "🟡 Осталось не больше суток"
REMINDER_THREE = "🟡 Осталось не больше трёх дней"
REMINDER_WEEK = "🟢 Осталось не больше недели"
REMINDER_HINT = "Откройте /start и выберите тариф для продления."
MAINTENANCE_END = "<b>Технические работы завершены</b>\n\nСервис доступен.\n\nОткройте /start для подключения."
OFFER_CHANGED = "<b>Условия обновились</b>\n\nОзнакомьтесь с новой офертой в /start."


# Compatibility for callers of the previous presentation module.
def home(uid, user, cfg, admin, trial, minimum=None):
    from .keyboards import home_rows

    return home_text(user, trial, minimum), home_rows(user, admin)


def keyboard(rows):
    from .keyboards import keyboard as build

    return build(rows)


BLOCK = "Заблокировать"
MORE = "Подробнее"

PAUSED = "Покупки приостановлены. Проверьте доступ позже."
DISABLED_PAY = "Платежи отключены. Вернитесь в меню."
NOT_PENDING = "Счёт уже закрыт. Проверьте историю."
NO_PRICE = "Цена дополнительного устройства пока не задана. Попробуйте позже."
STALE = "Счёт устарел. Обновите историю покупок."
RELOAD = "Откройте список тарифов ещё раз."
REMOVED = "Устройство уже отвязано. Обновите список."
UNLIMITED = "без ограничений"


def invoice(order):
    use = data_size(order["traffic"]) if order["traffic"] else UNLIMITED
    return f"Лимит устройств · {order['devices']}. Трафик · {use}. Разовый платёж."


def tariff_label(item, limit, trial):
    limit_text = quantity(limit, ("устройство", "устройства", "устройств"))
    text = f"{term(item)} · {limit_text}"
    if item["traffic"]:
        text += f" · {data_size(item['traffic'])}"
    if not trial:
        text += f" · {item['stars']} ⭐"
    return text


def version_text(version):
    return f"{OFFER}\n\n<blockquote>Версия <code>{escape(version)}</code></blockquote>"


def mismatch(uid):
    return f"<b>Проверка платежа</b>\n\nДанные не совпали с заказом.\n\nСверьте платёж Stars пользователя <code>{uid}</code>."


AUDIENCES = {
    "trial": "Пробная подписка",
    "all": "Все пользователи",
    "active": "Активная подписка",
    "expired": "Истёкшая подписка",
    "none": "Без покупок",
}
CAMPAIGN_LABELS = {
    "queued": "Ожидают",
    "sending": "Отправляются или результат неизвестен",
    "blocked": "Заблокировали бота",
    "failed": "Ошибки",
    "sent": "Доставлено",
    "draft": "Черновик",
    "running": "Идёт отправка",
    "done": "Завершена",
    "canceled": "Отменено",
}

SETTING_HINTS = {
    "notice": "Введите текст уведомления о техработах до 1 000 символов.",
    "devices": "Введите лимит для новых заказов от 1 до 1 000 или 0 для лимита из тарифа.",
    "slot_stars": "Введите цену места в Stars или 0, чтобы отключить покупку.",
    "offer_version": "Введите новую версию оферты до 32 символов. Пользователи получат уведомление.",
}
SET_LINK = "Отправьте HTTPS-ссылку."


def prompt(text):
    return f"<b>Ввод данных</b>\n\n{text}\n\n<blockquote>Ответьте в течение 5 минут. Для отмены отправьте /admin.</blockquote>"


def timestamp(value):
    return value.astimezone(MSK).strftime("%d.%m.%Y %H:%M") if value else "—"


def user_card(u):
    state = "Доступ ограничен" if u["blocked"] else "Доступ разрешён"
    return (
        f"<b>Пользователь</b>\n\n{state}\n\n"
        f"Telegram · <code>{u['id']}</code> {escape(u['username'] or '')}\n"
        f"Подписка · <b>{escape(u['status'] or 'Нет подписки')}</b> · {timestamp(u['expires_at'])}\n"
        f"Лимит · <b>{u['actual'] or '—'}</b> · индивидуальный {u['devices'] or '—'}\n"
        f"Трафик · {data_size(u['traffic'] or 0)}\n\n"
        f"<blockquote expandable>Регистрация · {timestamp(u['created_at'])} МСК\n"
        f"Remnawave · <code>{escape(u['remote'] or '—')}</code>\nСквад · <code>{escape(u['squad'] or '—')}</code>\n"
        f"Обновлено · {timestamp(u['synced_at'])} МСК</blockquote>\n\nВыберите действие."
    )


def report_text(rows):
    lines = []
    for row in rows:
        line = f"{escape(row['Показатель'])} · <b>{escape(str(row['Значение']))}</b>"
        if sum(map(len, lines)) + len(line) > 3600:
            lines.append("Остальные данные доступны в CSV.")
            break
        lines.append(line)
    return (
        "<b>Статистика</b>\n\n"
        + "\n".join(lines[:4])
        + "\n\n<blockquote expandable>"
        + "\n".join(lines[4:])
        + "</blockquote>\n\nВыберите период или скачайте отчёт."
    )


def payment_list(spec, rows):
    lines = ["<b>Платежи</b>", f"Фильтр · <code>{escape(spec)}</code> · МСК"]
    for row in rows:
        payment = escape(str(row["payment"] or "—"))
        lines.append(
            f"{timestamp(row['created_at'])} · {PERIODS.get(row['months'], 'Подписка')} · <b>{row['amount']} {row['currency']}</b>\n"
            f"{row['status']} · {row['delivery']} · возврат {row['refunded']}\n"
            f"<blockquote expandable>Пользователь <code>{row['uid']}</code>\nЗаказ <code>{escape(row['id'])}</code>\nПлатёж <code>{payment}</code></blockquote>"
        )
    return "\n\n".join(
        lines
        + [
            "Выберите фильтр или скачайте CSV."
            if rows
            else "Заказов нет. Измените фильтр."
        ]
    )


def tariff_list(rows):
    lines = ["<b>Тарифы</b>"]
    for row in rows:
        state = "Включён" if row["enabled"] else "Выключен"
        lines.append(
            f"<b>{term(row)}</b> · {state}\n{row['price'] / 100:.2f} ₽ · {row['stars']} ⭐ · {row['devices']} устр. · {data_size(row['traffic']) if row['traffic'] else '∞'}"
        )
    return "\n\n".join(lines + ["Выберите срок для изменения."])


def config_text(section, cfg):
    if section == "maintenance":
        state = "Включён" if cfg["maintenance"] == "1" else "Выключен"
        sales = "Приостановлены" if cfg["paused"] == "1" else "Без паузы"
        return f"<b>Техрежим</b>\n\n{state}\n\nПокупки · {sales}\n<blockquote expandable>{escape(cfg['notice'])}</blockquote>\n\nПри смене режима пользователи получат уведомление."
    if section == "devices":
        limit = cfg["devices"] if cfg["devices"] != "0" else "по тарифу"
        return f"<b>Устройства</b>\n\nЛимит для новых заказов · <b>{limit}</b>\n\nИндивидуальный лимит имеет приоритет.\n\nВыберите настройку."
    lines = [
        label + " · <code>" + escape(cfg[key][:150] or "—") + "</code>"
        for key, label in LABELS.items()
    ]
    return (
        "<b>Настройки</b>\n\n<blockquote expandable>"
        + "\n".join(lines)
        + "</blockquote>\n\nПосле изменения условий обновите версию оферты."
    )


def confirm_text(text):
    return f"<b>Подтверждение</b>\n\n{text}\n\nПроверьте данные перед подтверждением."


def squad_card(q, usage):
    return (
        f"<b>Сквад</b>\n\n{escape(q['name'][:120])} · приоритет {q['priority']}\n"
        f"<code>{escape(q['id'])}</code>\n{usage}\n\n"
        + (
            "Выберите действие."
            if q["present"]
            else "Сквад не найден. Обновите список."
        )
    )


def log_text(rows):
    lines = [
        f"{timestamp(r['created_at'])} · <code>{r['uid']}</code> · {escape(r['action'][:140])}"
        for r in rows
    ]
    return "<b>Журнал действий</b>\n\nВремя по Москве\n\n" + (
        "\n".join(lines) or "Записей пока нет."
    )


def grant_question(target, value):
    return f"Выдать подписку на <b>{PERIODS.get(int(value), 'выбранный срок')}</b> пользователю <code>{target}</code>?"


def block_question(target):
    return f"Заблокировать пользователя <code>{target}</code>?"


SQUADS = "<b>Сквады</b>\n\nГруппы отсортированы по приоритету.\n\nВыберите группу для настройки."
FIND_TEXT = "<b>Поиск</b>\n\nНайдено несколько пользователей. Выберите Telegram ID."
NOTE_SENT = "<b>Уведомление</b>\n\nСообщение в очереди на отправку."
BAD_FORMAT = "<b>Ошибка ввода</b>\n\nПроверьте формат данных и повторите действие."
CONFIRM = "Подтвердить"
USER_ACTIONS = (
    "Синхронизировать",
    "История покупок",
    "Выдать подписку",
    "Изменить срок",
    "Лимит устройств",
    "Перенести",
    "Уведомить",
    "Разблокировать",
)
PERIOD_LABELS = ("Сегодня", "7 дней", "30 дней", "Всё время")
CHOOSE_PERIOD = "Выбрать период"
CSV = "Скачать CSV"
SEARCH = "Поиск"
CONFIGURE = "Настроить"
EXCLUDE = "Исключить"
ENABLE = "Включить"
REFRESH_SQUADS = "Обновить из Remnawave"


def tariff_buttons(row):
    label = term(row)
    return f"{label} · Изменить", f"{label} · " + (
        "Выкл." if row["enabled"] else "Вкл."
    )


def cfg_labels(section, cfg):
    if section == "devices":
        return [
            "Изменить лимит",
            f"Доп. место · {cfg['slot_stars']} ⭐",
            "Найти пользователя",
        ]
    return [
        "Завершить техработы" if cfg["maintenance"] == "1" else "Начать техработы",
        "Возобновить покупки" if cfg["paused"] == "1" else "Приостановить покупки",
        "Текст уведомления",
    ]


def squad_label(q):
    return f"{q['name'][:40]} · {q['used']}/{q['capacity']}" + (
        "" if q["enabled"] and q["present"] else " · выкл."
    )


CAMPAIGN_MENU = "<b>Рассылка</b>\n\nВыберите аудиторию или откройте недавнюю рассылку."
CAMPAIGN_NEW = "<b>Новая рассылка</b>\n\nОтветьте текстом, фото или видео. Можно использовать форматирование Telegram."
CAMPAIGN_BUTTONS = "<b>Кнопки рассылки</b>\n\nОтправьте до восьми строк в формате <code>Название | https://example.org</code>."
CAMPAIGN_EDIT = "Изменить кнопки"
CAMPAIGN_SEND = "Подтвердить отправку"
CANCEL = "Отменить"
STOP = "Остановить"
SQUAD = "Сквад"


def audience_preview(name):
    return f"<b>Предпросмотр</b>\n\nАудитория · {escape(name)}\n\nПроверьте сообщение выше и подтвердите отправку."


def campaign_state(name):
    return f"<b>Рассылка</b>\n\n{escape(name)}"


INVALID_SETTING = "Некорректное значение настройки."

USED_VERSION = "Эта версия уже использовалась. Выберите новую."

USER_MISSING = "Пользователь не найден."

RETRY = "Повторите действие."

FILTER_EXPIRED = "Фильтр устарел. Повторите поиск."

CSV_TOO_LARGE = "Более 50 000 заказов. Уточните фильтр для CSV."

NO_SQUAD = "Сквад не найден."

SET_PRICES = "Сначала укажите цены."

CHECK_SQUAD = "Проверьте наличие сквада и вместимость."

CONFIRM_EXPIRED = "Подтверждение истекло или уже использовано."

OPEN_ADMIN = "Откройте /admin заново."

MEDIA_ONLY = "Поддерживаются только текст, фото и видео."

BUTTON_FORMAT = (
    "Проверьте название и HTTPS-ссылку каждой кнопки. Ответьте на запрос ещё раз."
)

DRAFT_CLOSED = "Черновик закрыт."

BROADCAST_MISSING = "Рассылка не найдена."

BUTTONS_CHANGED = "Кнопки изменились. Подтвердите новый предпросмотр."

REOPEN_CAMPAIGN = "Откройте раздел рассылок заново."

WAIT = "⏳ Ожидание VPN"
CHECK = "Проверить доступность"
QR = "QR-код"
QR_PRIVATE = "<b>QR-код подписки</b>\n\nОтсканируйте его на своём устройстве. Не передавайте код другим."
WELCOME = "<b>Добро пожаловать в 1VPN</b>\n\n"


def term(row):
    if row.get("trial"):
        return "Пробный доступ"
    if row.get("period_days"):
        return quantity(row["period_days"], ("день", "дня", "дней"))
    months = row.get("period_months") or row.get("months", row.get("id"))
    return PERIODS.get(months) or quantity(months, ("месяц", "месяца", "месяцев"))


def trial_label(hours):
    value = (
        quantity(hours // 24, ("день", "дня", "дней"))
        if hours % 24 == 0
        else quantity(hours, ("час", "часа", "часов"))
    )
    return f"Попробовать {value}"


def trial_info(hours):
    return f"<b>Пробный доступ</b>\n\nБесплатно на <b>{quantity(hours, ('час', 'часа', 'часов'))}</b> · 1 устройство\nБез карты и автоматического продления.\n\nДоступ можно активировать один раз."


def price_review(plan, count, base, extra, total, until, offer=None):
    title = term(plan) if plan else "Дополнительные устройства"
    first = f"Тариф · {base} ⭐\n" if plan else f"До {date(until)} · без продления\n"
    from .promo import price

    final = price(total, offer)
    line = (
        f"Промокод <code>{escape(offer['code'])}</code> · −{offer['pct']}% · −{total - final} ⭐\n"
        if final < total
        else ""
    )
    return f"<b>{title}</b>\n\n{first}Устройств · <b>{count}</b>\nДоплата за {extra} доп. устр. · {total - base} ⭐\n\n{line}Итого · <b>{final} ⭐</b>"


PROMO = "Промокод"
PROMO_INFO = "Отправьте код сообщением. Скидка действует один раз на аккаунт при покупке или продлении подписки. Отдельная покупка устройств оплачивается без скидки."


def promo_text(p):
    state = (
        f"Выбран <code>{escape(p['code'])}</code> · <b>−{p['pct']}%</b>"
        if p
        else "Промокод не выбран"
    )
    return f"<b>Промокод</b>\n\n{state}\n\n{PROMO_INFO}"


def promo_admin(rows):
    return "<b>Промокоды</b>\n\n" + (
        "\n\n".join(
            f"<code>{r['code']}</code> · −{r['pct']}% · {'активен' if r['enabled'] else 'отключён'}\nПокупок · <b>{r['uses']}</b> · Возвратов · {r['refunds']}"
            for r in rows
        )
        or "Пока нет промокодов."
    )


SHOP_PAY = "Оплатить через ЮKassa"
