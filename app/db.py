from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy import text
from .config import env, admins, demo


class Problem(Exception):
    """Safe for end users."""


engine = create_async_engine(
    env("DATABASE_URL"), pool_pre_ping=True, hide_parameters=True
)
tx = async_sessionmaker(engine, expire_on_commit=False).begin


async def run(s, sql, **params):
    return await s.execute(text(sql), params)


async def one(s, sql, **params):
    row = (await run(s, sql, **params)).mappings().first()
    return dict(row) if row else None


async def many(s, sql, **params):
    return [dict(row) for row in (await run(s, sql, **params)).mappings()]


async def settings(s, uid=None):
    defaults = {
        k: env(k.upper())
        for k in "support offer_url offer_version ios android windows macos linux androidtv privacy_url channel_url site_url".split()
    }
    defaults.update(
        maintenance="0",
        trial_enabled="1",
        trial_hours="72",
        slot_price="6000",
        paused="0",
        devices="0",
        notice="Ведём технические работы. Попробуйте позже.",
    )
    defaults.update(
        {r["key"]: r["value"] for r in await many(s, "select * from settings")}
    )
    defaults.setdefault("slot_stars", "0")
    if not demo() and env("REQUIRE_SALES_DOCUMENTS") == "1":
        from .templates import link

        root = env("PUBLIC_URL").rstrip("/")
        docs = [defaults[k] for k in ("offer_url", "privacy_url")]
        ready = bool(
            defaults["offer_version"]
            and not defaults["offer_version"].startswith(("trial-", "free-"))
            and len(set(docs)) == 2
            and all(
                link(url) and not url.startswith((root + "/mini/", root + "/admin"))
                for url in docs
            )
        )
        defaults["sales_locked"] = not ready
        defaults["shop_review"] = not ready and env("SHOP_ORDER_TERMS") == "1"
        if not ready and uid is not None:
            defaults.update(
                offer_version="free-1",
                offer_url=root + "/mini/terms",
                privacy_url=root + "/mini/data",
            )
    if demo():
        defaults.update(
            offer_version="trial-open-2"
            if uid is not None and uid not in admins
            else "trial-2",
            offer_url="terms",
        )
        if env("PUBLIC_URL").startswith("https://"):
            defaults["privacy_url"] = env("PUBLIC_URL").rstrip("/") + "/mini/data"
            defaults["test_url"] = env("PUBLIC_URL").rstrip("/") + "/mini/terms"
    return defaults


async def notify(s, uid, key, body):
    await run(
        s,
        "insert into notifications(uid,key,body) values(:u,:k,:b) on conflict do nothing",
        u=uid,
        k=key,
        b=body,
    )


async def alert(s, key, body):
    for uid in admins:
        await notify(s, uid, f"admin:{uid}:{key}", body)
