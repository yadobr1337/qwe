import hmac
import logging
import time
from contextlib import asynccontextmanager

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import Update
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, PlainTextResponse

from . import portal, dashboard, mini
from .config import admins, bot, demo, env, redis, validate
from .db import Problem, engine, one, run, tx, settings
from .payments import hook
from .ui import acknowledge, dp
from .web import router


def check_secret(value, name):
    expected = env(name)
    if len(expected) < 32 or not hmac.compare_digest(expected.encode(), value.encode()):
        raise HTTPException(403)


@asynccontextmanager
async def lifespan(app):
    validate()
    yield
    await bot.session.close()
    await redis.aclose()
    await engine.dispose()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

app.include_router(router)
app.include_router(portal.router)
app.include_router(dashboard.router)
app.include_router(mini.router)


@app.middleware("http")
async def errors(request, call_next):
    path = request.url.path
    shop = bool(env("YOOKASSA_CONFIG_KEY")) and path in {
        "/shop",
        "/shop/",
        "/shop/code",
        "/shop/login",
        "/shop/pay",
        "/shop/return",
    }
    if env("ADMIN_ONLY") == "1":
        if path in {"/", "/portal/login", "/portal/code", "/admin/"}:
            return RedirectResponse(
                "/admin",
                303,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
        if (
            not shop
            and path.startswith(("/portal", "/shop"))
            and path
            not in {
                "/portal/session",
                "/portal/logout",
                "/portal/totp",
                "/portal/admin-link",
                "/portal/static/Inter.ttf",
            }
        ):
            return PlainTextResponse(
                "Личный кабинет временно отключён.",
                404,
                headers={"Cache-Control": "no-store"},
            )
    if (
        demo()
        and path.startswith(("/shop", "/yookassa/"))
        and not (shop and request.method == "GET" and path in {"/shop", "/shop/"})
    ):
        return PlainTextResponse("Платежи отключены", 403)
    try:
        if (
            not demo()
            and env("REQUIRE_SALES_DOCUMENTS") == "1"
            and path.startswith("/shop/")
            and request.method == "POST"
        ):
            async with tx() as s:
                cfg = await settings(s)
                if cfg.get("sales_locked") and not cfg.get("shop_review"):
                    return PlainTextResponse("Покупки пока недоступны.", 403)
        response = await call_next(request)
    except Exception as exc:
        logging.error("Request failure: %s", type(exc).__name__)

        return PlainTextResponse("Сервис временно недоступен", 503)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = (
        "same-origin" if shop or path == "/portal/login" else "no-referrer"
    )
    if path not in {"/mini", "/mini/"}:
        response.headers["X-Frame-Options"] = "DENY"
    return response


@app.get("/health")
async def health():
    async with tx() as s:
        await run(s, "select 1")
    await redis.ping()
    return {"ok": True}


@app.post("/telegram")
async def telegram(request: Request):
    check_secret(
        request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), "TELEGRAM_SECRET"
    )
    update = Update.model_validate(await request.json(), context={"bot": bot})
    return await process_update(update, webhook_reply=True)


async def process_update(update: Update, webhook_reply=False):
    started = time.monotonic()
    if update.callback_query:
        # Acknowledge even a duplicate or rate-limited tap before database work.
        await acknowledge(update.callback_query)
    msg = update.message
    critical = (
        update.pre_checkout_query
        or msg
        and (msg.successful_payment or msg.refunded_payment)
    )
    sender = (
        update.event.from_user
        if update.event_type in ("message", "callback_query", "pre_checkout_query")
        else None
    )
    if sender and not critical and sender.id not in admins:
        key = f"vpn:rate:{sender.id}"
        async with redis.pipeline() as pipe:
            n, _ = await pipe.incr(key).expire(key, 3, nx=True).execute()
        if n > 15:
            return {"ok": True}
    async with tx() as s:
        fresh = await one(
            s,
            "insert into telegram_updates(id) values(:i) on conflict do nothing returning id",
            i=update.update_id,
        )
        if fresh:
            try:
                answer = await dp.feed_update(
                    bot,
                    update,
                    webhook_reply=webhook_reply,
                    acknowledged=bool(update.callback_query),
                )
                if msg and (msg.text or "").startswith("/start"):
                    logging.getLogger("uvicorn.error").info(
                        "Start processed in %.0f ms",
                        (time.monotonic() - started) * 1000,
                    )
                if isinstance(answer, dict) and answer.get("method") == "sendMessage":
                    return answer
            except (TelegramBadRequest, TelegramForbiddenError) as exc:
                logging.warning("Rejected Telegram response: %s", type(exc).__name__)
    return {"ok": True}


@app.post("/yookassa/{secret}")
async def payment(secret: str, request: Request):
    check_secret(secret, "YOOKASSA_WEBHOOK_SECRET")
    try:
        await hook(await request.json())
    except (ValueError, Problem, KeyError, TypeError):
        raise HTTPException(400) from None
    return {"ok": True}
