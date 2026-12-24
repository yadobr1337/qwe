All modules in app/, Python 3.12. app.db exports async context manager tx() yields AsyncSession s, async one(s, sql, **params) -> dict|None, many -> list[dict], run -> result. PostgreSQL SQL :named binds. app.config exports env(name, default='') -> str, admins set[int], bot (aiogram Bot HTML), redis (async Redis). app.db async notify(s, uid, key, body) unique text key HTML, alert(s,key,body) admins, async settings(s) -> dict str:str keys maintenance ('0'/'1'), notice, paused ('0'/'1'), devices ('0'=use tariff), offer_url, offer_version, support, ios,android,windows,macos,linux. app.db.Problem(Exception) user-safe Russian text.
Tables (id text unless stated, money integer kopecks RUB or units XTR, *_at timestamptz):
users(id bigint PK Telegram, username text, blocked bool, devices int nullable individual, created_at, unreachable bool)
consents(uid bigint,version text,created_at)
subscriptions(uid bigint PK, remote text unique UUID, squad text, status text uppercase ACTIVE etc, expires_at, devices int, traffic bigint used bytes, synced_at) 
tariffs(id int PK months 1,3,12, price int, stars int, devices int, traffic bigint bytes 0 unlimited, enabled bool)
squads(id text UUID,name text,enabled bool,capacity int,priority int,used int panel count)
orders(id text UUID,uid bigint,months int,amount int,currency text RUB/XTR/MANUAL,devices int,traffic bigint,squad text,remote text,status text pending/paid/canceled/refunded,delivery text waiting/planned/done/void,renewal bool,created_at,paid_at,activated_at,target_at,refunded int default 0)
payments(id text PK external,order_id text unique,created_at)
refunds(id text PK,order_id text,amount int,created_at)
settings(key text PK,value text)
audit(id bigserial,uid bigint,action text,created_at)
broadcasts(id text PK,uid bigint,audience text,body text,kind text text/photo/video,media text nullable,buttons jsonb list of [label,url],status text draft/running/canceled/done,created_at)
notifications(key text PK,uid bigint,body text,broadcast text nullable,status text queued/sent/blocked/failed/sending,created_at)
app.core async register(uid,username), accept(uid,version), checkout(uid,months,currency,request_id,email=None) returns order dict, grant(uid,months,request_id) manual; async sync(uid) returns normalized subscription dict with extra 'url' or None; devices(uid) -> list of raw device dicts (hwid,deviceModel,platform,osVersion); unlink(uid,hwid); refresh_squads(); modify(uid, **changes) supported keys blocked bool, devices int, squad str, days signed int. Methods own transactions. 
app.admin async handle_admin(event: Message|CallbackQuery) -> bool, callback prefix a: and /admin. app.campaign async handle_campaign(event)->bool (admin calls it first), prefix b:, entry b:menu, also async announce(s,body) to queue all. app.campaign async tick() handles delivery and reminders. app.ui exports dp Dispatcher, calls handle_admin. app.payments async check(order_id), async stars(uid, payload, currency, amount, charge=None, refund=False)->bool (charge=None precheckout), async hook(data:dict), async reconcile(). app.web router APIRouter web checkout. No circular imports. No secrets logged. Tests use pytest asyncio and real PostgreSQL via DATABASE_URL. Do not edit other modules or commit; root integrates.

## 004–006
Tariff id and orders.months are selectors, not duration. Use period_days and period_months snapshots, trial_hours and trial, devices, extra_devices, base_amount, addon_until, reserve_until. Shared core.trial(uid), checkout(..., devices=target, expected_amount=amount), accept(uid, version, channel). Trial entitlement is consumed only on confirmed panel delivery. Manual squad definitions use UUID and optional nodes metadata from accessible-nodes. No infrastructure writes. See PLATFORM.md for origins, bot, dashboard and worker.

008. promos(code,pct,enabled,created_at), users.promo_code и снимок orders(promo_code,discount_pct,discount_amount). amount остаётся суммой к оплате, в копейках либо XTR. На аккаунт разрешена одна оплаченная подписка с каждым кодом. Возврат не восстанавливает код. Ввод не расходует скидку. Отдельные места, trial и ручная выдача исключены. legal_drafts — частные редактируемые тексты владельца, не публичные условия.

Mini App с Bearer-сессией. POST /mini/review (tariff, email при чеке), /mini/pay (nonce и accept), /mini/payment/{oid} только для своего заказа. Суммы RUB в копейках. Условия привязаны к uid, срок действия 600 с. consents.channel=mini с версией order-v1:{oid} обозначает embedded. Подтверждение выдачи только сервером после проверки ЮKassa.

Уточнение Mini App. /mini/review принимает method (bank_card по умолчанию или sbp). Для consents.channel=mini с orders.yoo_method=sbp применяется redirect на страницу провайдера с возвратом /mini/sbp-return. При yoo_method NULL остаётся embedded. Ссылка выдаётся только владельцу открытого заказа, возврат из банка сам по себе не подтверждает оплату.

Новые Mini App заказы СБП и карт используют orders.yoo_method=sbp или bank_card, redirect, возврат /mini/payment-return. POST /mini/pay и /mini/payment/{oid} могут принять ticket (64 hex). POST /mini/continue обменивает одноразовый ticket на ссылку провайдера, TTL 90 с. Не создаёт заказы и не меняет статус оплаты.
