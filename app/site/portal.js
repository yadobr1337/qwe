"use strict";
const $ = id => document.getElementById(id);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
} [c]));
const money = v => (v / 100).toLocaleString("ru-RU") + " ₽";
const date = v => new Date(v).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "numeric",
    month: "long",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit"
}) + " МСК";
const period = p => [p.period_months ? (p.period_months === 12 ? "1 год" : p.period_months + " мес.") : "", p.period_days ? p.period_days + " дн." : ""].filter(Boolean).join(" ");
const button = (id, label, primary = false) => '<button data-act="' + id + '" class="' + (primary ? 'primary' : '') + '">' + label + '</button>';
const link = (url, label, style = "") => url ? '<a class="' + style + '" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + label + '</a>' : "";
const arrow = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14m-7-7 7 7-7 7"/></svg>';
const login = label => '<a class="btn primary" href="/portal/login">' + label + arrow + '</a>';
let pendingBefore = false,
    user = {},
    info = {},
    sub = {},
    count, minimum, plan, id, page = 0,
    pollTimer, timer;
const modal = $("modal");

function show(title, html) {
    if ($("message")) document.body.append($("message"));
    modal.innerHTML = '<div class="row"><h3>' + esc(title) + '</h3>' + button('close', '×') + '</div>' + html;
    if (!modal.open) modal.showModal()
}

function toast(text) {
    const target = modal.open ? modal : document.body;
    target.append($("message") || Object.assign(document.createElement("div"), {
        id: "message",
        role: "status"
    }));
    $("message").textContent = text;
    clearTimeout(timer);
    timer = setTimeout(() => {
        if ($("message")) $("message").textContent = ""
    }, 5500)
}
modal.addEventListener("close", () => {
    if ($("message")) document.body.append($("message"));
    modal.innerHTML = ""
});
async function api(url, data) {
    const r = await fetch(url, data ? {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": user.csrf
        },
        body: JSON.stringify(data)
    } : {});
    const result = await r.json().catch(() => ({}));
    if (!r.ok) throw Error(typeof result.detail === "string" ? result.detail : "Сервис временно недоступен. Повторите позже.");
    return result
}

function error(e) {
    if (e.message === "⏳ Ожидание VPN") {
        clearTimeout(pollTimer);
        if (modal.open) modal.close();
        $("intro").innerHTML = '<div class="box">⏳ Ожидание VPN</div>';
        for (const id of ["plans", "history", "guide", "faq"]) $(id).replaceChildren();
        window.scrollTo(0, 0);
        return
    }
    toast(e.message)
}
const platforms = {
    ios: "iOS",
    android: "Android",
    windows: "Windows",
    macos: "macOS",
    linux: "Linux",
    androidtv: "Android TV"
};

function guide() {
    const ua = navigator.userAgent;
    const os = /Android TV|SMART-TV/i.test(ua) ? "androidtv" : /Android/i.test(ua) ? "android" : /iPhone|iPad/.test(ua) || (/Mac/.test(ua) && navigator.maxTouchPoints > 1) ? "ios" : /Win/.test(ua) ? "windows" : /Mac/.test(ua) ? "macos" : "linux";
    $("guide").innerHTML = '<div class="box"><h2>Как подключить VPN</h2><label>Ваша платформа<select id="os">' + Object.entries(platforms).map(([k, v]) => '<option value="' + k + '">' + v + '</option>').join("") + '</select></label><div id="steps"></div></div>';
    $("os").value = os;
    $("os").onchange = () => {
        const k = $("os").value;
        $("steps").innerHTML = '<ol><li>Установите VPN-клиент для ' + platforms[k] + '.</li><li>Скопируйте ссылку в кабинете и добавьте подписку в приложении из буфера обмена.</li><li>Выберите сервер и включите VPN.</li></ol><div class="actions">' + link(info.links[k + "_app"], "Скачать приложение", "btn primary") + link(info.links[k], "Инструкция", "btn") + (sub.url ? button("copy", "Скопировать ссылку") : "") + '</div>'
    };
    $("os").onchange()
}

function plans() {
    $("plans").innerHTML = '<h2>' + (sub.active ? "Продлить подписку" : "Тарифы") + '</h2><div class="grid">' + (info.plans.map(p => '<article><h3>' + period(p) + '</h3><strong>' + money(p.price) + '</strong><p>Устройств в тарифе — ' + p.devices + '<br>Дополнительно — ' + money(p.extra_price) + ' за место</p>' + button("plan:" + p.id, "Выбрать " + arrow) + '</article>').join("") || "<p>Сейчас нет доступных тарифов.</p>") + '</div>'
}

function order(pid) {
    if (!user.uid) {
        location.href = "/portal/login";
        return
    }
    if (info.paused) {
        toast("Покупки временно приостановлены.");
        return
    }
    plan = pid ? info.plans.find(p => p.id === pid) : {
        id: 0,
        devices: sub.devices,
        price: 0,
        extra_price: sub.slot,
        max_devices: sub.max_devices
    };
    minimum = pid ? Math.max(plan.minimum || plan.devices, sub.active ? sub.devices : 0) : sub.devices + 1;
    if (minimum > plan.max_devices) {
        toast("Лимит тарифа ниже текущего числа устройств.");
        return
    }
    count = minimum;
    id = crypto.randomUUID();
    show(pid ? period(plan) : "Дополнительные места", '<p>' + (pid ? "На весь срок подписки" : "До " + date(sub.expires_at) + ". Срок не изменится.") + '</p><div class="row">' + button("minus", "−") + '<b id="quantity"></b>' + button("plus", "+") + '</div><p id="calc"></p><strong id="total"></strong>' + (info.receipts && !info.demo ? '<label>Email для чека<input required type="email" id="email"></label>' : '') + (info.demo ? '<p>Тестовый режим. Платежи отключены.</p>' : button("pay", "Перейти к оплате", true)));
    calculate()
}
const total = () => plan.price + (count - plan.devices) * plan.extra_price;

function calculate() {
    $("quantity").textContent = count + " устр.";
    $("calc").textContent = (plan.id ? money(plan.price) + " + " : "") + (count - plan.devices) + " × " + money(plan.extra_price);
    $("total").textContent = "Итого " + money(total());
    modal.querySelector('[data-act=minus]').disabled = count <= minimum;
    modal.querySelector('[data-act=plus]').disabled = count >= plan.max_devices
}
async function historyView() {
    clearTimeout(pollTimer);
    const rows = await api("/portal/history?page=" + page);
    const states = {
        pending: "Ожидает оплаты",
        paid: "Оплачен",
        canceled: "Отменён",
        refunded: "Возвращён"
    };
    $("history").innerHTML = '<h2>История платежей</h2>' + (rows.slice(0, 10).map(r => '<div class="row item"><div>' + (r.trial ? "Пробный доступ" : !r.months ? "Устройства" : period(r)) + ' · ' + (r.currency === "RUB" ? money(r.amount) : r.currency === "XTR" ? r.amount + " Stars" : "Без оплаты") + '<br><small>' + date(r.created_at) + '</small></div><div>' + (r.status === "paid" && r.delivery === "void" ? "Возврат в обработке" : r.status === "paid" && r.delivery !== "done" ? "Обрабатывается" : states[r.status]) + '</div>' + (r.status === "pending" && r.currency === "RUB" ? button("resume:" + esc(r.id), "Продолжить оплату") : "") + '</div>').join("") || "<p>Заказов пока нет.</p>") + '<div class="actions">' + (page ? button("prev", "Назад") : "") + (rows.length > 10 ? button("next", "Далее") : "") + button("reload", "Обновить") + '</div>';
    if (!page) {
        const pending = rows.some(r => r.status === "pending" || r.status === "paid" && ["planned", "waiting"].includes(r.delivery));
        if (pendingBefore && !pending) {
            location.reload();
            return
        }
        pendingBefore = pending;
        if (pending) pollTimer = setTimeout(() => historyView().catch(error), 12000)
    }
}

function account() {
    const days = Math.ceil((Date.parse(sub.expires_at) - Date.now()) / 86400000);
    $("intro").innerHTML = '<div class="box"><span class="kicker">' + esc(user.name) + ' · ' + user.uid + '</span><h2>' + (sub.active ? (sub.trial ? "Пробный доступ" : "Подписка активна") : sub.expires_at ? "Срок подписки истёк" : "Подписки пока нет") + '</h2>' + (sub.active ? '<p>До ' + date(sub.expires_at) + ' · Осталось дней — ' + days + '<br>' + (sub.traffic ? 'Трафик — ' + (sub.traffic / 2 ** 30).toLocaleString('ru-RU', {
        maximumFractionDigits: 2
    }) + ' ГБ' : 'Трафик пока не использован') + '</p>' : "") + '<div class="actions">' + (sub.url ? button("copy", "Скопировать ссылку", true) + button("qr", "QR-код") + '<a class="btn" href="#guide">Установка</a>' : "") + (!sub.active && info.trial ? button("trial", "Попробовать " + info.trial + " ч", true) : "") + '<a class="btn" href="#plans">' + (sub.active ? "Продлить" : "Купить") + '</a></div>' + (sub.url ? '<details><summary>Ссылка подписки</summary><div>' + esc(sub.url) + '<br>Не передавайте её другим.</div></details>' : "") + '</div>' + (sub.active ? '<div class="box"><h3>Устройства · ' + sub.list.length + ' из ' + sub.devices + '</h3>' + sub.list.map((d, i) => '<div class="row item">' + esc(d.name) + ' · ' + (i + 1) + button("unlink:" + i, "Отвязать") + '</div>').join("") + (!sub.trial && sub.slot && sub.max_devices > sub.devices ? '<div class="actions">' + button("plan:0", "Добавить устройство") + '</div>' : "") + '</div>' : "")
}
async function start() {
    const params = new URLSearchParams(location.search);
    if (params.has("admin")) {
        location.replace("/portal/login?admin=1");
        return
    }
    if (params.has("error")) toast(params.get("error") === "setup" ? "Вход через Telegram пока не настроен." : "Войдите через Telegram ещё раз.");
    [user, info] = await Promise.all([api("/portal/session"), api("/portal/info")]);
    const l = info.links;
    $("auth").innerHTML = user.uid ? '<div class="actions-user row">' + (/^https:\/\//.test(user.picture) ? '<img alt="" src="' + esc(user.picture) + '">' : "") + button("logout", "Выйти") + '</div>' : login("Войти");
    $("links").innerHTML = link(l.offer_url, "Оферта") + link(l.privacy_url, "Конфиденциальность") + link(l.support, "Поддержка") + link(l.channel_url, "Канал") + (info.terms ? button("terms", "Условия тестирования") : "");
    if (info.notice) {
        $("intro").innerHTML = '<div class="box">' + esc(info.notice) + '</div>';
        return
    }
    if (user.uid && !info.accepted) {
        $("intro").innerHTML = '<div class="box"><h1>Добро пожаловать</h1><p>Перед подключением ознакомьтесь с условиями.</p><div class="actions">' + (info.terms ? button("terms", "Условия тестирования") : link(l.offer_url, "Публичная оферта", "btn")) + (l.offer_url || info.terms ? button("accept", "Принимаю условия", true) : "Оферта пока недоступна.") + '</div></div>';
        return
    }
    if (user.uid) {
        await historyView();
        try {
            sub = await api("/portal/subscription");
            account()
        } catch (e) {
            $("intro").innerHTML = '<div class="box">' + esc(e.message) + ' ' + button("reload", "Повторить") + '</div>';
            return
        }
    } else {
        $("intro").innerHTML = '<div class="hero"><span class="kicker">1VPN / Личный кабинет</span><h1>Один VPN.<br>Все ваши устройства.</h1><p>Подключайте телефон и компьютер, управляйте подпиской и устройствами в одном месте.</p><div class="actions">' + login("Войти через Telegram") + '<a class="btn" href="#plans">Тарифы</a></div>' + (info.trial ? '<p>Первые ' + info.trial + ' ч бесплатно · Без карты</p>' : "") + '</div>'
    }
    plans();
    guide();
    if (location.hash === '#history' && user.uid) $('history').scrollIntoView();
    $("faq").innerHTML = '<h2>Частые вопросы</h2>' + [
        ["Нужно ли создавать новый аккаунт?", "Войдите с тем же аккаунтом Telegram, который используете в боте. Подписка и заказы общие."],
        ["Можно ли добавить устройство?", "В платной подписке можно докупить места до конца текущего срока. Перед оплатой вы увидите сумму и дату окончания."],
        ["Что произойдёт при продлении?", "Если подписка активна, новый срок прибавится к оставшемуся. Если она закончилась, срок начнётся с новой активации."]
    ].map(([q, a]) => '<details><summary>' + q + '</summary><div>' + a + '</div></details>').join("")
}
document.addEventListener("click", async ev => {
    const b = ev.target.closest("[data-act]");
    if (!b) return;
    const [action, value] = b.dataset.act.split(":");
    if (action === "close") {
        modal.close();
        return
    }
    if (action === "terms") {
        show("Условия", "<details open><summary>Редакция " + esc(info.version) + "</summary><div>" + esc(info.terms) + "</div></details>");
        return
    }
    if (action === "plan") {
        order(+value);
        return
    }
    if (action === "plus" || action === "minus") {
        count += action === "plus" ? 1 : -1;
        calculate();
        return
    }
    if (action === "qr") {
        show("QR-код подписки", '<img src="/portal/qr" alt="QR-код"><small>Не передавайте код другим.</small>');
        return
    }
    if (action === "unlink") {
        show("Отвязать устройство?", "<p>" + esc(sub.list[value].name) + "</p>" + button("confirm:" + value, "Отвязать", true));
        return
    }
    b.disabled = true;
    try {
        if (action === "copy") {
            try {
                await navigator.clipboard.writeText(sub.url);
                toast("Ссылка скопирована")
            } catch {
                show("Скопируйте ссылку вручную", "<p>" + esc(sub.url) + "</p>")
            }
            return
        }
        if (action === "next" || action === "prev") {
            page += action === "next" ? 1 : -1;
            await historyView();
            return
        }
        if (action === "pay" || action === "resume") {
            if (action === "pay" && $("email") && !$("email").reportValidity()) return;
            const result = action === "pay" ? await api("/shop/checkout", {
                request_id: id,
                plan: plan.id,
                devices: count,
                amount: total(),
                email: $("email")?.value || ""
            }) : await api("/shop/continue/" + value, {});
            if (result.url) {
                location.assign(result.url);
                return
            }
        } else if (action === "confirm") await api("/portal/unlink", {
            key: sub.list[value].key
        });
        else if (action !== "reload") await api("/portal/" + action, {
            version: info.version
        });
        location.href = "/"
    } catch (e) {
        error(e)
    } finally {
        b.disabled = false
    }
});
start().catch(e => {
    $("intro").innerHTML = '<p>Не удалось загрузить кабинет. Попробуйте позже.</p>' + button("reload", "Обновить");
    error(e)
})
