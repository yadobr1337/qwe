import asyncio
import logging
import time
from pathlib import Path
from . import core, payments, campaign
from .db import tx, one, run, many, alert
from .config import redis, validate


async def fulfillment():
    async with tx() as s:
        order = await one(
            s,
            """update orders set retry_at=now()+interval '60 seconds'
         where id=(select id from orders where status='paid' and delivery in ('waiting','planned')
         and retry_at<=now() order by retry_at limit 1 for update skip locked) returning id""",
        )
    if order:
        try:
            await core.deliver(order["id"])
        except Exception as exc:
            logging.warning("Delivery %s: %s", order["id"], type(exc).__name__)
            async with tx() as s:
                await alert(
                    s,
                    "delivery:" + order["id"],
                    "Не удалось выдать заказ " + order["id"] + ". Повтор через минуту.",
                )


async def synchronize():
    async with tx() as s:
        rows = await many(
            s,
            "select uid from subscriptions where synced_at<now()-interval '15 minutes' order by synced_at limit 20",
        )
    for row in rows:
        try:
            await core.sync(row["uid"])
        except Exception:
            async with tx() as s:
                await alert(
                    s,
                    f"sync:{int(time.time() // 3600)}",
                    "Ошибка синхронизации Remnawave. Проверьте панель и привязки.",
                )


async def inventory():
    await core.refresh_squads()
    async with tx() as s:
        await run(
            s, "delete from telegram_updates where created_at<now()-interval '7 days'"
        )
        for q in await many(
            s, "select id from squads where enabled and used>=capacity"
        ):
            await alert(
                s,
                f"full:{q['id']}:{int(time.time() // 86400)}",
                "Заполнен сквад " + q["id"],
            )


async def loop(job, seconds):
    while True:
        try:
            async with asyncio.timeout(max(90, seconds * 2)):
                await job()
        except Exception as exc:
            logging.error("%s: %s", job.__name__, type(exc).__name__)
            try:
                async with tx() as s:
                    await alert(
                        s,
                        f"job:{job.__name__}:{int(time.time() // 3600)}",
                        "Ошибка фоновой задачи " + job.__name__,
                    )
            except Exception:
                logging.error("Cannot persist alert")
            await asyncio.sleep(3)
        await asyncio.sleep(seconds)


async def heartbeat():
    await redis.ping()
    async with tx() as s:
        await run(s, "select 1")
    Path("/tmp/heartbeat").touch()


async def main():
    from . import dashboard

    validate()
    await asyncio.gather(
        loop(heartbeat, 10),
        loop(fulfillment, 0.5),
        loop(dashboard.tick, 2),
        loop(payments.reconcile, 30),
        loop(synchronize, 10),
        loop(inventory, 180),
        loop(campaign.tick, 0.1),
    )


if __name__ == "__main__":
    asyncio.run(main())
