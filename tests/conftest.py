import os
import pytest
import pytest_asyncio

os.environ["BOT_BANNERS"] = "0"
os.environ["BOT_TOKEN"] = "123456:test"
os.environ["ADMIN_IDS"] = "123"
os.environ["BILLING_MODE"] = "live"
os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL", "postgresql+asyncpg://vpn@127.0.0.1:55439/vpn_test"
)
os.environ["OFFER_VERSION"] = "1"
os.environ["OFFER_URL"] = "https://example.org/offer"
from app.db import engine, tx, run


@pytest_asyncio.fixture
async def pg():
    if not engine.url.database.endswith("_test"):
        pytest.fail("Use a disposable *_test database")
    async with tx() as s:
        await run(
            s,
            "truncate promos,legal_drafts,yoo_store,users,tariffs,squads,settings,audit,broadcasts,notifications,telegram_updates cascade",
        )
        await run(s, "insert into tariffs(id) values(1),(3),(12)")
    yield
    await engine.dispose()
