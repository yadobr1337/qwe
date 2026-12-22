"""Read-only, Moscow-time reports. Monetary storage stays in minor units."""

import csv
import io
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .db import Problem, many, one

MSK = timezone(timedelta(hours=3))


def period(spec):
    today = datetime.now(MSK).replace(hour=0, minute=0, second=0, microsecond=0)
    if spec == "all":
        return datetime(1970, 1, 1, tzinfo=MSK), datetime(9999, 1, 1, tzinfo=MSK)
    if spec in ("1", "7", "30"):
        return today - timedelta(days=int(spec) - 1), today + timedelta(days=1)
    try:
        first, last = spec.split(",")
        start, end = [
            datetime.strptime(day.strip(), "%Y-%m-%d").replace(tzinfo=MSK)
            for day in (first, last)
        ]
        if start.year >= 1970 and end >= start:
            return start, end + timedelta(days=1)
    except (ValueError, OverflowError):
        pass
    raise Problem("Укажите даты начала и конца в формате ГГГГ-ММ-ДД,ГГГГ-ММ-ДД.")


def csv_data(rows):
    if not rows:
        raise Problem("Нет данных для выгрузки.")

    def safe(v):
        if isinstance(v, str) and v.lstrip().startswith(
            ("=", "+", "-", "@", "＝", "＋", "－", "＠")
        ):
            return "'" + v
        return v

    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";")
    writer.writerow(rows[0].keys())
    for row in rows:
        writer.writerow(safe(v) for v in row.values())
    return out.getvalue().encode("utf-8-sig")


def integer(v, minimum=1, maximum=2_147_483_647):
    if re.fullmatch(r"-?[0-9]{1,19}", v) and minimum <= int(v) <= maximum:
        return int(v)
    raise Problem(f"Укажите целое число от {minimum} до {maximum}.")


def kopecks(v):
    if not re.fullmatch(r"[0-9]{1,8}([.,][0-9]{1,2})?", v):
        raise Problem("Укажите сумму в рублях, например 250,50.")
    return integer(str(int(Decimal(v.replace(",", ".")) * 100)))


def payment_filter(spec):
    if spec == "all":
        return "true", {}
    key, _, value = spec.partition(" ")
    value = value.strip()
    if key == "user":
        return "o.uid=:value", {"value": integer(value, 1, 2**63 - 1)}
    if key == "id" and 0 < len(value) <= 256:
        return "(o.id=:value or p.id=:value)", {"value": value}
    if key == "status" and value in ("paid", "pending", "canceled", "refunded"):
        return "o.status=:value", {"value": value}
    if key == "date":
        start, end = period(f"{value},{value}")
        return "o.created_at>=:start and o.created_at<:end", {
            "start": start,
            "end": end,
        }
    if key in ("rub", "xtr"):
        return "o.amount=:value and o.currency=:cur", {
            "value": kopecks(value) if key == "rub" else integer(value),
            "cur": key.upper(),
        }
    raise Problem("Неизвестный фильтр платежей.")


async def payments(s, spec, offset=0, limit=6):
    where, params = payment_filter(spec)
    return await many(
        s,
        f"""select o.id,p.id as payment,o.uid,o.months,o.currency,
        case when o.currency='RUB' then round(o.amount/100.0,2) else o.amount end as amount,
        case when o.currency='RUB' then round(o.refunded/100.0,2) else o.refunded end as refunded,
        o.status,o.delivery,o.created_at,o.paid_at,o.activated_at,o.squad
        from orders o left join payments p on o.id=p.order_id where {where}
        order by o.created_at desc,o.id limit :lim offset :off""",
        **params,
        lim=limit,
        off=offset,
    )


async def squads(s):
    return await many(
        s,
        """select q.*,(select count(distinct o.uid) from orders o
    where o.squad=q.id and not renewal and (o.status='paid' or (o.status='pending' and reserve_until>now()))
    and not exists(select 1 from subscriptions v where v.uid=o.uid and v.squad=q.id and v.expires_at>now())
    and delivery in ('waiting','planned')) as reserved
    from squads q order by priority,name,id""",
    )


def occupancy(q):
    cap, used, reserved = q["capacity"], q["used"], q["reserved"]
    ratio = f"{100 * used / cap:.1f}%" if cap else "лимит не задан"
    return f"{used}/{cap} · {ratio} · резерв {reserved} · свободно {max(0, cap - used - reserved)}"


async def statistics(s, spec):
    start, end = period(spec)
    params = {"start": start, "end": end}
    counters = await one(
        s,
        """select count(*) as total,
        count(*) filter(where created_at>=now()-interval '24 hours') as day,
        count(*) filter(where created_at>=now()-interval '7 days') as week,
        count(*) filter(where created_at>=now()-interval '30 days') as month,
        count(*) filter(where created_at>=:start and created_at<:end) as new,
        (select count(*) from subscriptions where status='ACTIVE' and expires_at>now()) as active,
        (select count(*) from subscriptions where status='EXPIRED' or expires_at<=now()) as expired
        from users""",
        **params,
    )
    sales = await one(
        s,
        """select count(*) as paid,count(*) filter(where renewal) as renewed,
        count(*) filter(where months=0) as addons,
        count(*) filter(where status='paid' and delivery in ('waiting','planned')) as waiting,
        count(*) filter(where months=1) as m1,count(*) filter(where months=3) as m3,
        count(*) filter(where months=12) as m12,
        (select count(*) from orders where currency!='MANUAL' and status='canceled'
        and created_at>=:start and created_at<:end) as canceled from orders
        where currency!='MANUAL' and status in ('paid','refunded') and paid_at>=:start and paid_at<:end""",
        **params,
    )
    result = {
        "Период (МСК)": {
            "1": "Сегодня",
            "7": "7 дней",
            "30": "30 дней",
            "all": "Всё время",
        }.get(spec, spec),
        "Пользователи сейчас": counters["total"],
        "Новые за 24 часа": counters["day"],
        "Новые за 7 дней": counters["week"],
        "Новые за 30 дней": counters["month"],
        "Активны сейчас": counters["active"],
        "Истекли сейчас": counters["expired"],
        "Новые за период": counters["new"],
        "Покупки": sales["paid"] - sales["renewed"] - sales["addons"],
        "Дополнительные устройства": sales["addons"],
        "Продления": sales["renewed"],
        "Успешные платежи": sales["paid"],
        "Отменённые по дате заказа": sales["canceled"],
        "Оплачены и ожидают выдачи": sales["waiting"],
        "Тариф 1 мес.": sales["m1"],
        "Тариф 3 мес.": sales["m3"],
        "Тариф 12 мес.": sales["m12"],
    }
    for cur in ("RUB", "XTR"):
        money = await one(
            s,
            """select coalesce(sum(amount),0) as gross,coalesce(avg(amount),0) as average,
            (select coalesce(sum(r.amount),0) from refunds r join orders o on o.id=r.order_id
            where o.currency=:cur and r.created_at>=:start and r.created_at<:end)
            + (select coalesce(sum(greatest(0, o.refunded-coalesce(r.total,0))),0)
               from orders o left join (select order_id,sum(amount) as total from refunds group by order_id) r
               on r.order_id=o.id where o.currency=:cur and o.refunded>0
               and coalesce(o.refund_seen_at,o.paid_at)>=:start
               and coalesce(o.refund_seen_at,o.paid_at)<:end) as returned
            from orders where status in ('paid','refunded') and currency=:cur
            and paid_at>=:start and paid_at<:end""",
            cur=cur,
            **params,
        )
        gross, refund = money["gross"], money["returned"]
        for title, n in (
            ("Выручка", gross),
            ("Возвраты", refund),
            ("После возвратов", gross - refund),
            ("Средний чек", money["average"]),
        ):
            result[f"{title}, {cur}"] = round(
                Decimal(n) / (100 if cur == "RUB" else 1), 2
            )
    for q in await squads(s):
        result[f"Сквад {q['name']} ({q['id']})"] = occupancy(q)
    return [{"Показатель": k, "Значение": v} for k, v in result.items()]
