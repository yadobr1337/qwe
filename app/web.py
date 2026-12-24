"""Standalone browser checkout. Browser identity is verified in the bot."""

import re
import json
import secrets
from html import escape
from urllib.parse import parse_qsl

from aiogram.exceptions import TelegramAPIError
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from . import yoo, promo
from .config import bot, env, redis, demo
from .core import checkout, quote, plan_limit
from .db import Problem, alert, many, one, settings, tx
from .payments import check

router = APIRouter(prefix="/shop")


def _page(title, content):
    return HTMLResponse(
        f"""<!doctype html><html lang="ru"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>1VPN · {title}</title><style>
    body{{background:#0d1421;color:#ebf3ff;font:17px/1.5 system-ui;margin:0}}
    main{{max-width:460px;margin:4vh auto;padding:18px}}
    strong,a{{color:#a5f3d0}}h1{{line-height:1.15;font-size:32px}}
    input,button,.pay{{font:inherit;padding:14px;box-sizing:border-box;border-radius:12px;
    width:100%;margin:8px 0;border:0;display:block}}
    button,.pay{{background:#3259e8;color:white;font-weight:600;cursor:pointer;text-align:center;text-decoration:none}}
    fieldset{{border:1px solid #33425d;border-radius:16px;margin:20px 0;padding:16px}}
    fieldset label{{display:block;padding:9px;cursor:pointer}}input[type=radio],input[type=checkbox]{{display:inline;width:auto;accent-color:#3259e8;margin-right:12px}}
    .plan{{display:flex;align-items:center;padding:12px;border:1px solid #33425d;border-radius:16px;margin:10px 0;cursor:pointer;background:#131e30}}
    .plan:has(:checked){{border-color:#6286ff;background:#172953}}
    .plan span{{flex:1}}small{{display:block;color:#b4c5dc;font-size:14px}}
    .plan strong{{white-space:nowrap}}.promo{{display:flex;gap:8px;align-items:center}}
    .promo input{{min-width:0}}.secondary{{width:auto;background:#243654;font-size:15px}}
    .promo input,input[type=email]{{background:#18263c;color:white;border:1px solid #425476}}
    fieldset{{padding:8px 12px}}fieldset label{{padding:3px}}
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
    store = None if demo() else await yoo.current()
    if not store or not store.ready or store.test and env("YOOKASSA_CONFIG_KEY"):
        return _page(
            "Магазин 1VPN",
            "<p>Продажи пока закрыты. Оплата подписок временно недоступна.</p>",
        )
    cfg = {}
    if env("YOOKASSA_CONFIG_KEY") or env("REQUIRE_SALES_DOCUMENTS") == "1":
        async with tx() as s:
            cfg = await settings(s)
    if (
        (cfg.get("sales_locked") and not cfg.get("shop_review"))
        or cfg.get("paused") == "1"
        or cfg.get("maintenance") == "1"
    ):
        return _page(
            "Магазин 1VPN",
            "<p>Покупки пока недоступны. Управлять действующей подпиской можно в боте.</p>",
        )
    from .templates import link

    documents = " · ".join(
        f'<a href="{escape(cfg[k])}">{title}</a>'
        for k, title in (
            ("offer_url", "Публичная оферта"),
            ("privacy_url", "Обработка данных"),
        )
        if not cfg.get("shop_review") and link(cfg.get(k, ""))
    )
    methods = " · ".join(yoo.METHODS[k] for k in store.methods)
    intro = (
        "Откройте /start в боте 1VPN."
        if cfg.get("shop_review")
        else "Сначала откройте /start в боте 1VPN и примите оферту."
    )
    return _page(
        "Вход в магазин",
        documents
        + f"""<p>ЮKassa · {methods}</p><p>{intro}
    Введите ваш числовой Telegram ID из личного кабинета.</p>
    <form method="post" action="/shop/code"><label>Telegram ID
    <input required name="uid" inputmode="numeric" pattern="[1-9][0-9]{{0,15}}"></label>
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
    return await catalog(int(uid), sid, True)


async def catalog(uid, sid, fresh=False, selection=None, error=""):
    selection = selection or {}
    async with tx() as s:
        cfg = await settings(s)
        offer = await promo.selected(s, uid)
        tariffs = await many(
            s,
            """select t.*,u.devices individual,sub.devices current_devices from tariffs t cross join users u left join subscriptions sub on sub.uid=u.id and sub.expires_at>now() and sub.status='ACTIVE'
            where u.id=:uid and t.enabled and not t.archived and t.price>0 order by t.id""",
            uid=int(uid),
        )
        pending = await one(
            s,
            "select id from orders where uid=:uid and currency='RUB' and status='pending'",
            uid=int(uid),
        )
    store = await yoo.current()
    content = '<form method="post" action="/shop/pay">'
    if pending:
        content += (
            '<button name="resume" value="1">Продолжить оплату через ЮKassa</button>'
        )
    else:
        plans = []
        selected = selection.get("choice", "").split(":")[0]
        for t in tariffs:
            devices = plan_limit(t, t["individual"], cfg, t["current_devices"])
            try:
                original = quote(t, "RUB", devices, cfg)["amount"]
                price = promo.price(original, offer)
            except Problem:
                continue
            period = (
                f"{t['period_days']} дн."
                if t["period_days"]
                else f"{t['period_months'] or t['id']} мес."
            )
            plans.append((str(t["id"]), price, devices, period))
        if not plans or not store.ready or not store.methods:
            return _page("Тарифы", "<p>Пока нет доступных тарифов.</p>")
        if selected not in {p[0] for p in plans}:
            selected = plans[0][0]
        for ident, price, devices, period in plans:
            checked = "checked" if ident == selected else ""
            content += f"""<label class="plan"><input type="radio" name="choice" value="{ident}:{price}" {checked} required>
            <span>{period}<small>Устройств · {devices}</small></span><strong>{price / 100:.2f} ₽</strong></label>"""
        content += "<fieldset><legend>Способ оплаты</legend>"
        method = selection.get("method")
        if method not in store.methods:
            method = next(iter(store.methods))
        for k in store.methods:
            content += f'<label><input type="radio" name="method" value="{k}" {"checked" if k == method else ""} required>{yoo.METHODS[k]}</label>'
        content += "</fieldset>"
        if store.receipts:
            content += f'<label>Email для чека<input name="email" type="email" required maxlength="254" value="{escape(selection.get("email", ""))}"></label>'
        if offer:
            content += f'<div class="promo"><span>Промокод <strong>{escape(offer["code"])} · −{offer["pct"]}%</strong><small>Скидка учтена в цене</small></span><button class="secondary" name="remove" value="1" formnovalidate>Убрать</button></div>'
        else:
            content += '<label for="promo">Промокод</label><div class="promo"><input id="promo" name="promo" placeholder="Если есть" maxlength="24"><button class="secondary" name="apply" value="1" formnovalidate>Применить</button></div>'
        if error:
            content += f'<p role="alert">{escape(error)}</p>'
        content += '<button name="pay" value="1">Оплатить через ЮKassa</button><small>Перед оплатой вы сможете проверить сумму заказа.</small>'
    response = _page("Тарифы", content + "</form>")
    if not fresh:
        return response
    response.set_cookie(
        "__Host-1vpn", sid, max_age=900, secure=True, httponly=True, samesite="lax"
    )
    return response


async def review_page(terms, sid, choice, email):
    from .templates import data_size

    token = secrets.token_urlsafe(32)
    choice = f"{terms['tariff']}:{terms['amount']}"
    payload = dict(choice=choice, method=terms["method"], email=email or "")
    await redis.set(f"shop:review:{sid}:{token}", json.dumps([terms, payload]), ex=600)
    period = f"{terms['days']} дн." if terms["days"] else f"{terms['months']} мес."
    traffic = data_size(terms["traffic"]) if terms["traffic"] else "без ограничений"
    action = "Продление" if terms["renewal"] else "Подключение"
    return _page(
        "Проверьте заказ",
        f"""<p>{action} 1VPN · Telegram ID {terms["uid"]}</p>
    <p>Срок доступа · {period}<br>Устройства · {terms["devices"]}<br>Трафик · {traffic}</p>
    <p>ЮKassa · {yoo.METHODS[terms["method"]]}<br><strong>К оплате {terms["amount"] / 100:.2f} ₽</strong></p>
    <p>Разовый платёж без автосписаний. После подтверждения оплаты доступ появится в боте 1VPN.</p>
    <form method="post" action="/shop/pay">
    <input type="hidden" name="confirm" value="{token}">
    <label><input type="checkbox" required name="accept" value="1">Принимаю условия этого заказа и подтверждаю сумму</label>
    <button>Перейти к оплате</button></form>""",
    )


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
    store = await yoo.current()
    if not store.ready or store.test and env("YOOKASSA_CONFIG_KEY"):
        return _page("Оплата недоступна", "<p>Попробуйте позже.</p>")
    try:
        if (
            form.get("promo", "").strip()
            or form.get("remove") == "1"
            or "apply" in form
        ):
            from .portal_auth import limit

            await limit(f"shop:promo:{uid}", 10)
            try:
                code = form.get("promo", "").strip()
                if not code and "remove" not in form:
                    raise Problem("Введите промокод.")
                await promo.apply(uid, code)
            except Problem as exc:
                return await catalog(uid, sid, selection=form, error=str(exc))
            return await catalog(uid, sid, selection=form)
        if form.get("resume") == "1":
            async with tx() as s:
                cfg = await settings(s)
                if (
                    (cfg.get("sales_locked") and not cfg.get("shop_review"))
                    or cfg["maintenance"] == "1"
                    or cfg["paused"] == "1"
                ):
                    raise Problem("Покупки временно приостановлены.")
                if not cfg.get("shop_review") and (
                    not cfg["offer_url"]
                    or not await one(
                        s,
                        "select 1 from consents where uid=:uid and version=:v",
                        uid=uid,
                        v=cfg["offer_version"],
                    )
                ):
                    raise Problem("Примите действующую оферту в /start.")
                order = await one(
                    s,
                    """select o.* from orders o join users u on u.id=o.uid where o.uid=:uid
                        and not u.blocked and currency='RUB' and status='pending'""",
                    uid=uid,
                )
                if (
                    order
                    and cfg.get("shop_review")
                    and not await one(
                        s,
                        "select 1 from consents where uid=:u and version=:v",
                        u=uid,
                        v="order-v1:" + str(order["id"]),
                    )
                ):
                    raise Problem("Заказ не подтверждён.")
            if not order:
                raise Problem("Открытых заказов нет. Проверьте историю покупок.")
        else:
            confirmed = None
            if "confirm" in form:
                token = form["confirm"]
                raw = (
                    await redis.get(f"shop:review:{sid}:{token}")
                    if re.fullmatch(r"[a-zA-Z0-9_-]{43}", token)
                    else None
                )
                if not raw or form.get("accept") != "1":
                    raise Problem("Подтверждение не получено. Выберите тариф заново.")
                confirmed, form = json.loads(raw)
            method = form.get("method")
            choice = form.get("choice", "")
            if method not in store.methods or not re.fullmatch(
                r"[1-9][0-9]{0,8}:[0-9]{1,10}", choice
            ):
                raise HTTPException(400)
            months, price = map(int, choice.split(":"))
            email = None
            if store.receipts:
                email = validate_email(
                    form.get("email", ""),
                    check_deliverability=False,
                    allow_smtputf8=False,
                ).ascii_email
            async with tx() as s:
                review = bool(
                    (await settings(s)).get("shop_review") and confirmed is None
                )
            order = await checkout(
                uid,
                months,
                "RUB",
                sid,
                email,
                expected_amount=None if review else price,
                yoo_method=method,
                review=review,
                confirmed_terms=confirmed,
            )
            if review:
                return await review_page(order, sid, choice, email)
        await redis.set("shop:order:" + sid, str(order["id"]), ex=900)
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
        return await result(request)
    discount = (
        f"<p>Промокод {escape(order['promo_code'])} · −{order['discount_pct']}% · экономия {order['discount_amount'] / 100:.2f} ₽</p>"
        if order.get("promo_code")
        else ""
    )
    label = yoo.METHODS.get(order["yoo_method"], "ЮKassa")
    period = (
        f"{order['period_days']} дн."
        if order["period_days"]
        else f"{order['period_months']} мес."
    )
    return _page(
        "Проверьте заказ",
        f"""<p>Подписка · {period} · Устройств — {order["devices"]}</p>{discount}<p>Способ оплаты · <strong>{label}</strong></p>
         <a class="pay" rel="noreferrer" href="{escape(url)}">Оплатить {order["amount"] / 100:.2f} ₽ в ЮKassa</a>""",
    )


@router.get("/return")
async def result(request: Request):
    sid = request.cookies.get("__Host-1vpn", "")
    if re.fullmatch(r"[a-zA-Z0-9_-]{43}", sid):
        uid = await redis.get("shop:session:" + sid)
        oid = await redis.get("shop:order:" + sid)
        if uid and oid:
            async with tx() as s:
                row = await one(
                    s,
                    "select status from orders where id=:o and uid=:u and currency='RUB'",
                    o=oid,
                    u=int(uid),
                )
            if row:
                if row["status"] == "paid":
                    return _page(
                        "Платёж получен", "<p>Статус подписки доступен в боте 1VPN.</p>"
                    )
                if row["status"] == "pending":
                    return _page(
                        "Проверяем оплату",
                        '<p>Это займёт несколько минут. Повторно платить не нужно.</p><a class="pay" href="/shop/return">Обновить статус</a>',
                    )
                return _page(
                    "Заказ закрыт", "<p>Проверьте историю покупок в боте 1VPN.</p>"
                )
    return _page(
        "Статус заказа",
        "<p>Проверьте историю покупок в боте 1VPN. Подписка появится после подтверждения платежа.</p>",
    )
