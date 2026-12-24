"""YooKassa configuration. Only the server holds the credential encryption key."""

import json
import re
from dataclasses import asdict, dataclass, field

import httpx
from cryptography.fernet import Fernet, InvalidToken

from .config import env, demo
from .db import Problem, one, run, tx

METHODS = {"sbp": "СБП", "bank_card": "Банковская карта"}


@dataclass(frozen=True)
class Store:
    shop: str
    secret: str = field(repr=False)
    test: bool = True
    receipts: bool = False
    methods: tuple = tuple(METHODS)
    vat: int = 1

    @property
    def ready(self):
        return bool(self.shop and self.secret and self.methods)


def legacy():
    return Store(
        env("YOOKASSA_SHOP_ID"),
        env("YOOKASSA_SECRET_KEY"),
        env("YOOKASSA_TEST", "1") == "1",
        env("YOOKASSA_RECEIPTS", "0") == "1",
        vat=int(env("YOOKASSA_VAT_CODE", "1")),
    )


def cipher():
    try:
        return Fernet(env("YOOKASSA_CONFIG_KEY").encode())
    except (ValueError, TypeError):
        raise Problem("Не настроено защищённое хранение ключа на сервере.") from None


async def current(s=None):
    if not env("YOOKASSA_CONFIG_KEY"):
        return legacy()
    if s is None:
        async with tx() as db:
            return await current(db)
    row = await one(s, "select credentials from yoo_store where singleton")
    if not row:
        return legacy()
    try:
        return Store(**json.loads(cipher().decrypt(row["credentials"].encode())))
    except (InvalidToken, ValueError, TypeError):
        raise Problem(
            "Не удалось открыть настройки ЮKassa. Проверьте конфигурацию сервера."
        ) from None


async def shop_url(s, cfg):
    from .templates import link

    root = env("PUBLIC_URL").rstrip("/")
    if (
        demo()
        or not link(root)
        or cfg["paused"] == "1"
        or cfg["maintenance"] == "1"
        or (cfg.get("sales_locked") and not cfg.get("shop_review"))
    ):
        return None
    try:
        store = await current(s)
    except Problem:
        return None
    if (
        not store.ready
        or store.test
        or not await one(
            s,
            "select 1 from tariffs where enabled and not archived and price>0 limit 1",
        )
    ):
        return None
    return root + "/shop"


async def inspect_shop(shop, secret):
    try:
        async with httpx.AsyncClient(timeout=7, trust_env=False) as client:
            response = await client.get(
                "https://api.yookassa.ru/v3/me", auth=(shop, secret)
            )
            if response.status_code in (401, 403):
                raise Problem(
                    "ЮKassa отклонила данные. Проверьте Shop ID и секретный ключ."
                )
            response.raise_for_status()
            info = response.json()
    except (httpx.HTTPError, ValueError):
        raise Problem(
            "ЮKassa не ответила. Данные не изменены. Повторите позже."
        ) from None
    if (
        not isinstance(info, dict)
        or str(info.get("account_id")) != shop
        or type(info.get("test")) is not bool
    ):
        raise Problem("ЮKassa не подтвердила магазин. Проверьте Shop ID.")
    if info.get("status", "enabled") != "enabled":
        raise Problem("Магазин пока не принимает платежи. Проверьте статус в ЮKassa.")
    return info


async def save(s, data):
    shop = data["shop"].strip()
    secret = data["secret"].strip()
    if not re.fullmatch(r"[1-9][0-9]{0,18}", shop) or not re.fullmatch(
        r"[!-~]{12,256}", secret
    ):
        raise Problem("Укажите числовой Shop ID и секретный ключ ЮKassa.")
    vault = cipher()
    info = await inspect_shop(shop, secret)
    methods = tuple(k for k in METHODS if k in (info.get("payment_methods") or []))
    if not methods:
        raise Problem(
            "Магазин не подтвердил карты или СБП. Проверьте подключённые способы в ЮKassa."
        )
    vat = int(data.get("vat") or 1)
    if not 1 <= vat <= 12:
        raise Problem("Проверьте код НДС.")
    receipts = bool(
        (info.get("fiscalization") or {}).get(
            "enabled", info.get("fiscalization_enabled")
        )
        or data.get("receipts") == "1"
    )
    cfg = Store(shop, secret, info["test"], receipts, methods, vat)
    await run(s, "select pg_advisory_xact_lock(1785007)")
    old = await current(s)
    if not demo() and cfg.test:
        raise Problem("Тестовый магазин нельзя подключить при включённых продажах.")
    if (old.shop, old.test) != (shop, cfg.test) and await one(
        s,
        "select 1 from orders where currency='RUB' and (status in ('pending','paid') or exists(select 1 from payments where order_id=orders.id)) limit 1",
    ):
        raise Problem(
            "Есть заказы другого магазина. Смена Shop ID или режима требует сверки."
        )
    if (old.receipts, old.vat) != (receipts, vat) and await one(
        s, "select 1 from orders where currency='RUB' and status='pending' limit 1"
    ):
        raise Problem(
            "Дождитесь завершения открытых платежей перед сменой настроек чеков."
        )
    sealed = vault.encrypt(json.dumps(asdict(cfg)).encode()).decode()
    await run(
        s,
        """insert into yoo_store(credentials) values(:value)
        on conflict(singleton) do update set credentials=excluded.credentials,updated_at=now()""",
        value=sealed,
    )


async def summary(s):
    cfg = await current(s)
    return dict(
        shop=cfg.shop,
        ready=cfg.ready,
        test=cfg.test,
        receipts=cfg.receipts,
        vat=cfg.vat,
        methods=[METHODS[k] for k in cfg.methods] if cfg.ready else [],
        demo=demo(),
        url=env("PUBLIC_URL").rstrip("/") + "/shop",
        writable=bool(env("YOOKASSA_CONFIG_KEY")),
    )
