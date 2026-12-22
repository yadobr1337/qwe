"""Standalone browser checkout. Browser identity is verified in the bot."""

import re
import secrets
from html import escape
from urllib.parse import parse_qsl

from aiogram.exceptions import TelegramAPIError
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from .config import bot, env, redis
from .core import checkout
from .db import Problem, alert, many, one, settings, tx
from .payments import check

router = APIRouter(prefix="/shop")


def _page(title, content):
    return HTMLResponse(
        f"""<!doctype html><html lang="ru"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>1VPN · {title}</title><style>
    body{{background:#0d1421;color:#ebf3ff;font:17px/1.5 system-ui;margin:0}}
    main{{max-width:460px;margin:9vh auto;padding:24px}}
    strong,a{{color:#72dfd1}}h1{{line-height:1.15;font-size:32px}}
    input,button,.pay{{font:inherit;padding:14px;box-sizing:border-box;border-radius:12px;
    width:100%;margin:8px 0;border:0;display:block}}
    button,.pay{{background:#72dfd1;color:#0d1421;font-weight:600;cursor:pointer;text-align:center;text-decoration:none}}
    p{{color:#b4c5dc}} </style><main><strong>1VPN</strong><h1>{title}</h1>
    {content}<p><a href="/shop">Вернуться к началу</a></p></main></html>""",
        headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        },
    )


async def _form(request):
    if (
        request.headers.get("origin") != env("PUBLIC_URL").rstrip("/")
        or request.headers.get("content-type", "").split(";")[0]
        != "application/x-www-form-urlencoded"
    ):
        raise HTTPException(403)
    body = await request.body()
    if len(body) > 2048:
        raise HTTPException(413)
    try:
        return dict(parse_qsl(body.decode(), max_num_fields=6, strict_parsing=True))
    except ValueError:
        raise HTTPException(400) from None


@router.get("")
@router.get("/")
async def home():
    return _page(
        "Вход в магазин",
        """<p>Сначала откройте /start в боте 1VPN и примите оферту.
    Введите ваш числовой Telegram ID из личного кабинета.</p>
    <form method="post" action="/shop/code"><label>Telegram ID
    <input required name="uid" inputmode="numeric" pattern="[1-9][0-9]{0,15}"></label>
    <button>Получить код в Telegram</button></form>""",
    )


@router.post("/code")
async def code(request: Request):
    uid = (await _form(request)).get("uid", "")
    if not re.fullmatch("[1-9][0-9]{0,15}", uid):
        raise HTTPException(400)
    challenge = secrets.token_urlsafe(32)
    if await redis.set("shop:rate:" + uid, "1", nx=True, ex=60):
        async with tx() as s:
            user = await one(
                s, "select id from users where id=:u and not blocked", u=int(uid)
            )
        if user:
            pin = f"{secrets.randbelow(100_000_000):08}"
            key = "shop:pin:" + challenge + ":" + pin
            await redis.set(key, uid, ex=300)
            try:
                await bot.send_message(
                    int(uid),
                    f"Код входа в 1VPN на {escape(env('PUBLIC_URL'))} — <code>{pin}</code>. Действует 5 минут. Никому его не сообщайте. Если вы не запрашивали код, проигнорируйте сообщение.",
                )
            except TelegramAPIError:
                await redis.delete(key)
    return _page(
        "Подтвердите вход",
        f"""<p>Если аккаунт доступен, код придёт в Telegram. Новый код можно запросить через минуту.</p>
    <form method="post" action="/shop/login"><input type="hidden" name="challenge" value="{challenge}">
    <label>Одноразовый код<input name="pin" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{{8}}" required></label>
    <button>Войти</button></form>""",
    )


@router.post("/login")
async def login(request: Request):
    form = await _form(request)
    challenge, pin = form.get("challenge", ""), form.get("pin", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", challenge) or not re.fullmatch(
        "[0-9]{8}", pin
    ):
        raise HTTPException(400)
    key = "shop:tries:" + challenge
    async with redis.pipeline() as pipe:
        tries, _ = await pipe.incr(key).expire(key, 300, nx=True).execute()
    uid = (
        await redis.getdel("shop:pin:" + challenge + ":" + pin) if tries <= 5 else None
    )
    if not uid:
        return _page("Код недействителен", "<p>Проверьте код или запросите новый.</p>")
    sid = secrets.token_urlsafe(32)
    await redis.set("shop:session:" + sid, uid, ex=900)
    async with tx() as s:
        cfg = await settings(s)
        tariffs = await many(
            s,
            """select t.*,u.devices individual from tariffs t cross join users u
            where u.id=:uid and t.enabled and not t.archived and t.price>0 order by t.id""",
            uid=int(uid),
        )
        pending = await one(
            s,
            "select id from orders where uid=:uid and currency='RUB' and status='pending'",
            uid=int(uid),
        )
    content = '<form method="post" action="/shop/pay">'
    if pending:
        content += '<button name="resume" value="1">Продолжить оплату заказа</button>'
    else:
        if env("YOOKASSA_RECEIPTS", "0") == "1":
            content += '<label>Email для чека<input name="email" type="email" required maxlength="254"></label>'
        for t in tariffs:
            devices = t["individual"] or int(cfg["devices"]) or t["devices"]
            period = (
                f"{t['period_days']} дн."
                if t["period_days"]
                else f"{t['period_months'] or t['id']} мес."
            )
            content += f"""<button name="months" value="{t["id"]}">{period} · {devices} устр. · {t["price"] / 100:.2f} ₽</button>"""
        if not tariffs:
            content = "<p>Пока нет доступных тарифов.</p>"
    response = _page("Ваша подписка", content + "</form>")
    response.set_cookie(
        "__Host-1vpn", sid, max_age=900, secure=True, httponly=True, samesite="strict"
    )
    return response


@router.post("/pay")
async def pay(request: Request):
    form = await _form(request)
    sid = request.cookies.get("__Host-1vpn", "")
    uid = (
        await redis.get("shop:session:" + sid)
        if re.fullmatch(r"[a-zA-Z0-9_-]{43}", sid)
        else None
    )
    if not uid:
        return _page("Войдите повторно", "<p>Сеанс истёк.</p>")
    uid = int(uid)
    if not env("YOOKASSA_SHOP_ID") or not env("YOOKASSA_SECRET_KEY"):
        return _page("Оплата недоступна", "<p>Попробуйте позже.</p>")
    try:
        if form.get("resume") == "1":
            async with tx() as s:
                cfg = await settings(s)
                if cfg["maintenance"] == "1" or cfg["paused"] == "1":
                    raise Problem("Покупки временно приостановлены.")
                if not cfg["offer_url"] or not await one(
                    s,
                    "select 1 from consents where uid=:uid and version=:v",
                    uid=uid,
                    v=cfg["offer_version"],
                ):
                    raise Problem("Примите действующую оферту в /start.")
                order = await one(
                    s,
                    """select o.* from orders o join users u on u.id=o.uid where o.uid=:uid
                        and not u.blocked and currency='RUB' and status='pending'""",
                    uid=uid,
                )
            if not order:
                raise Problem("Открытых заказов нет. Проверьте историю покупок.")
        else:
            if not re.fullmatch(r"[1-9][0-9]{0,8}", form.get("months", "")):
                raise HTTPException(400)
            email = None
            if env("YOOKASSA_RECEIPTS", "0") == "1":
                email = validate_email(
                    form.get("email", ""),
                    check_deliverability=False,
                    allow_smtputf8=False,
                ).ascii_email
            order = await checkout(uid, int(form["months"]), "RUB", sid, email)
        url = await check(order["id"])
    except EmailNotValidError:
        return _page(
            "Проверьте email", "<p>Вернитесь назад и исправьте адрес для чека.</p>"
        )
    except Problem as exc:
        if str(exc) == "⏳ Ожидание VPN":
            return HTMLResponse(
                '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>1VPN</title><p>⏳ Ожидание VPN</p></html>'
            )
        return _page("Покупка недоступна", f"<p>{escape(str(exc))}</p>")
    except RuntimeError:
        async with tx() as s:
            await alert(
                s, f"checkout:{uid}", "Ошибка при оформлении платежа. Проверьте ЮKassa."
            )
        return _page(
            "Платёж обрабатывается",
            "<p>Войдите снова через несколько минут, чтобы проверить заказ.</p>",
        )
    if not url:
        return await result()
    return _page(
        "Проверьте заказ",
        f"""<p>Подписка · {order["period_days"]} дн. + {order["period_months"]} мес. · Устройств — {order["devices"]}</p>
         <a class="pay" rel="noreferrer" href="{escape(url)}">Оплатить {order["amount"] / 100:.2f} ₽ в ЮKassa</a>""",
    )


@router.get("/return")
async def result():
    return _page(
        "Статус заказа",
        f"""<p>Проверьте историю покупок. Подключение появится после подтверждения платежа.</p>
         <a href="{escape(env("SITE_URL") or env("PUBLIC_URL"))}/#history">Личный кабинет</a>""",
    )
