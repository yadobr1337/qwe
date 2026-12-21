from app import campaign, reports
from app.db import many, run, tx


async def test_reminders_are_persistent(pg):
    async with tx() as s:
        await run(s, "insert into users(id) values(1),(2),(3),(4)")
        await run(
            s,
            """insert into subscriptions(uid,remote,status,expires_at)
            select id,cast(id as text),'ACTIVE',now()+delay from (values
            (1,interval '6 days'),(2,interval '2 days'),(3,interval '23 hours'),(4,interval '-1 hour')) as t(id,delay)""",
        )
        await campaign.reminders(s)
    async with tx() as s:
        await campaign.reminders(s)
        rows = await many(s, "select key from notifications order by uid")
        assert [x["key"].split(":")[-1] for x in rows] == ["7", "3", "1", "0"]


async def test_financial_report(pg):
    async with tx() as s:
        await run(s, "insert into users(id) values(1)")
        await run(
            s,
            """insert into orders(id,uid,months,amount,currency,devices,status,paid_at) values
            ('a',1,1,10000,'RUB',2,'paid',now()),('b',1,3,20000,'RUB',3,'pending',null),
            ('c',1,12,0,'MANUAL',5,'paid',null),('d',1,1,20,'XTR',2,'paid',now())""",
        )
        await run(s, "insert into refunds(id,order_id,amount) values('r','a',1500)")
        rows = await reports.statistics(s, "all")
        data = {x["Показатель"]: x["Значение"] for x in rows}
        assert data["После возвратов, RUB"] == 85
        assert data["Выручка, XTR"] == 20
        assert data["Покупки"] == 2
        assert data["Средний чек, RUB"] == 100
