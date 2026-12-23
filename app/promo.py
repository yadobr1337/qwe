"""Promo prices in integer minor units. One paid subscription per code and account."""

import re
from .db import Problem, one, many, run, tx


def normalize(value):
    code = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,24}", code):
        raise Problem(
            "Введите от 3 до 24 латинских букв, цифр, дефисов или символов подчёркивания."
        )
    return code


async def manage(s, code, pct=None, enabled=None):
    code = normalize(code)
    if enabled is None:
        if not str(pct).isdigit() or not 1 <= int(pct) <= 99:
            raise Problem("Укажите скидку от 1 до 99%.")
        if not await one(
            s,
            "insert into promos(code,pct) values(:c,:p) on conflict do nothing returning code",
            c=code,
            p=int(pct),
        ):
            raise Problem("Такой промокод уже есть. Выберите другое название.")
    elif not await one(
        s,
        "update promos set enabled=:v where code=:c returning code",
        v=enabled,
        c=code,
    ):
        raise Problem("Промокод не найден.")
    return code


async def listing(s, limit=100, offset=0):
    return await many(
        s,
        """select p.code,p.pct,p.enabled,count(o.id) filter(where o.status='paid' and o.refund_requested_at is null) uses,count(o.id) filter(where o.status='refunded') refunds from promos p
        left join orders o on o.promo_code=p.code and o.status in ('paid','refunded')
        group by p.code order by p.created_at desc,p.code limit :n offset :start""",
        n=limit,
        start=offset,
    )


async def selected(s, uid, lock=False):
    return await one(
        s,
        """select p.code,p.pct from users u join promos p on p.code=u.promo_code
        where u.id=:u and p.enabled and not exists(select 1 from orders o
        where o.uid=u.id and o.promo_code=p.code and o.status in ('paid','refunded'))"""
        + (" for share of p" if lock else ""),
        u=uid,
    )


async def apply(uid, value):
    code = normalize(value) if value else None
    async with tx() as s:
        if not await one(
            s, "select id from users where id=:u and not blocked for update", u=uid
        ):
            raise Problem("Откройте /start в боте.")
        if await one(
            s,
            "select 1 from orders where uid=:u and status='pending' and months>0",
            u=uid,
        ):
            raise Problem(
                "У вас есть открытый заказ. Завершите его или дождитесь отмены."
            )
        if code and not await one(
            s, "select 1 from promos where code=:c and enabled for share", c=code
        ):
            raise Problem("Промокод не найден или отключён. Проверьте написание.")
        await run(s, "update users set promo_code=:c where id=:u", u=uid, c=code)
        row = await selected(s, uid)
        if code and not row:
            raise Problem("Вы уже использовали этот промокод.")
        return row


def price(amount, offer):
    if not offer:
        return amount
    # Round the discount to the nearest minor unit. No zero-value invoices.
    return max(1, amount - (amount * offer["pct"] + 50) // 100)
