"""Durable, operator-confirmed access changes."""

from datetime import UTC, datetime, timedelta
from html import escape
from uuid import uuid4

from . import core, rw
from .db import Problem, alert, notify, one, run, tx

AUDIENCE = """from users u join subscriptions v on v.uid=u.id
where not u.blocked and v.expires_at>now() and v.status='ACTIVE' and
(:a='active' or (:a='paid' and not v.trial and exists(
select 1 from orders o where o.uid=u.id and o.status='paid' and o.delivery='done'
and o.currency!='MANUAL' and o.months>0))
or (:a='trial' and v.trial) or :a='squad:'||v.squad or :a='user:'||cast(u.id as text))"""


def message(days, reason):
    return f"Подписка продлена на {days} дн.\n\n{reason}"


async def draft(s, actor, audience, days, reason, send):
    count = await one(s, "select count(*) as n " + AUDIENCE, a=audience)
    if not count["n"]:
        raise Problem("Нет подходящих активных подписок.")
    job = str(uuid4())
    await run(
        s,
        """insert into day_jobs(id,actor,audience,days,reason,send)
    values(:j,:u,:a,:d,:r,:n)""",
        j=job,
        u=actor,
        a=audience,
        d=days,
        r=reason,
        n=send,
    )
    return {
        "job": job,
        "count": count["n"],
        "text": message(days, reason),
        "send": send,
    }


async def confirm(s, actor, job):
    row = await one(
        s,
        """update day_jobs set confirmed_at=now() where id=:j
      and actor=:u and confirmed_at is null and created_at>now()-interval '30 minutes'
      returning audience""",
        j=job,
        u=actor,
    )
    if row:
        await run(
            s,
            "insert into day_targets(job,uid) select :j,u.id " + AUDIENCE,
            j=job,
            a=row["audience"],
        )
    elif not await one(
        s,
        "select 1 from day_jobs where id=:j and actor=:u and confirmed_at is not null",
        j=job,
        u=actor,
    ):
        raise Problem("Предпросмотр устарел.")


async def award(uid, job):
    # First commit the target. An ambiguous remote update must never add days twice.
    for apply in (False, True):
        async with tx() as s:
            user = await core.lock_user(s, uid)
            task = await one(
                s,
                """select t.*,j.days,j.reason,j.send from day_targets t join day_jobs j on j.id=t.job
            where t.uid=:u and t.job=:j and state='queued' for update of t""",
                u=uid,
                j=job,
            )
            if not task:
                return
            if await one(
                s,
                "select 1 from orders where uid=:u and status='paid' and delivery='planned'",
                u=uid,
            ):
                raise Problem("Сначала завершите выдачу заказа.")
            if not apply and task["target_at"]:
                continue
            row = await core.current(s, uid)
            if not row:
                raise Problem("Не найдена подписка.")
            expires = datetime.fromisoformat(row["expireAt"])
            if not apply:
                if expires <= datetime.now(UTC):
                    raise Problem("Срок истёк, требуется проверка места.")
                await run(
                    s,
                    """update day_targets set before_at=:b,target_at=:t where job=:j and uid=:u""",
                    b=expires,
                    t=expires + timedelta(days=task["days"]),
                    j=job,
                    u=uid,
                )
                continue
            target = task["target_at"]
            if expires != target:
                if expires != task["before_at"] or expires <= datetime.now(UTC):
                    raise Problem("Срок изменился, требуется ручная сверка.")
                changes = {"expireAt": target.isoformat()}
                if user["blocked"]:
                    changes["status"] = "DISABLED"
                row = await rw.write(uid, row["uuid"], **changes)
            sub = await core.save(s, uid, row)
            if sub["expires_at"] != target:
                raise Problem("Панель не подтвердила срок.")
            await run(
                s,
                "update day_targets set state='done',error=null where uid=:u and job=:j",
                u=uid,
                j=job,
            )
            if task["send"]:
                await notify(
                    s,
                    uid,
                    f"days:{job}:{uid}",
                    escape(message(task["days"], task["reason"])),
                )


async def sync_ban(uid):
    async with tx() as s:
        user = await core.lock_user(s, uid)
        due = (
            user["blocked"]
            and user["ban_until"]
            and user["ban_until"] <= datetime.now(UTC)
        )
        if not due and not user["ban_sync"]:
            return
        blocked = user["blocked"] and not due
        row = await core.current(s, uid)
        if row:
            valid = datetime.fromisoformat(row["expireAt"]) > datetime.now(UTC)
            if blocked or valid:
                expected = "DISABLED" if blocked else "ACTIVE"
                if row["status"] != expected:
                    row = await rw.write(uid, row["uuid"], status=expected)
                if row["status"] != expected:
                    raise Problem("Панель не подтвердила статус.")
            await core.save(s, uid, row)
        if due:
            await run(s, "update users set blocked=false where id=:u", u=uid)
            await run(
                s,
                "insert into audit(uid,action) values(0,:a)",
                a=f"Автоматическая разблокировка {uid}",
            )
        await run(s, "update users set ban_sync=false where id=:u", u=uid)
        text = (
            "Доступ ограничен. " + escape(user["ban_reason"] or "")
            if blocked
            else "Блокировка снята. Проверьте срок подписки в кабинете."
        )
        await notify(s, uid, f"ban:{uuid4()}", text)


async def tick():
    async with tx() as s:
        ban = await one(
            s,
            """select id from users where ban_sync or (blocked and ban_until<=now())
        order by random() limit 1""",
        )
        task = await one(
            s,
            """select t.uid,t.job from day_targets t join day_jobs j on j.id=t.job
        where state='queued' order by j.confirmed_at,t.uid limit 1""",
        )
    if ban:
        try:
            await sync_ban(ban["id"])
        except Exception:
            async with tx() as s:
                await alert(
                    s,
                    f"ban:{ban['id']}:{datetime.now(UTC):%Y%m%d%H}",
                    f"Не удалось синхронизировать блокировку {ban['id']}.",
                )
    if task:
        try:
            await award(**task)
        except Exception as exc:
            async with tx() as s:
                await run(
                    s,
                    "update day_targets set state='failed',error=:e where job=:job and uid=:uid and state='queued'",
                    e=str(exc) if isinstance(exc, Problem) else "Ошибка синхронизации",
                    **task,
                )
