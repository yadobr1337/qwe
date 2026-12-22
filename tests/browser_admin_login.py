"""Browser-only login journey with intercepted HTTP, a synthetic token and TOTP."""

from pathlib import Path
from playwright.sync_api import sync_playwright

site = Path("app/dashboard_ui")
with sync_playwright() as pw:
    for engine in (pw.webkit, pw.chromium):
        browser = engine.launch()
        page = browser.new_page(viewport={"width": 320, "height": 710}, is_mobile=True)
        page.set_default_timeout(5000)
        state = {"used": False, "verified": False}
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        origin = "https://test.invalid"
        key = "X" * 43

        def intercept(route):
            req = route.request
            path = req.url.split(".invalid/")[-1].split("?")[0]
            if path == "admin":
                return route.fulfill(
                    path=site / "index.html",
                    headers={
                        "Referrer-Policy": "no-referrer",
                        "Content-Type": "text/html; charset=utf-8",
                    },
                )
            if path.startswith("admin/static/"):
                return route.fulfill(path=site / path.split("/")[-1])
            if path == "portal/session":
                return route.fulfill(
                    json=dict(
                        uid=123 if state["used"] else None,
                        admin=state["used"],
                        verified=state["verified"],
                        bot="sample_bot",
                        csrf="demo",
                    )
                )
            if path == "portal/admin-link":
                assert (
                    req.headers.get("origin") == origin
                    and req.headers.get("x-1vpn-login") == "1"
                )
                assert req.post_data == key
                state["used"] = True
                return route.fulfill(json={"ok": True})
            if path == "portal/totp":
                assert (
                    req.headers.get("origin") == origin
                    and req.headers.get("x-csrf-token") == "demo"
                )
                state["verified"] = True
                return route.fulfill(json={"ok": True})
            if path == "admin/api/overview":
                assert state["verified"]
                return route.fulfill(status=503, json={"detail": "Тестовый ответ"})
            return route.abort()

        page.route("**/*", intercept)
        page.goto(origin + "/admin")
        page.get_by_text("Открыть бота", exact=True).wait_for()
        page.goto("about:blank")
        page.goto(origin + "/admin#login=" + key)
        field = page.locator("input[name=code]")
        field.fill("000000")
        assert page.url == origin + "/admin"
        assert page.evaluate("document.documentElement.scrollWidth===320")
        page.get_by_role("button", name="Войти", exact=True).click()
        page.get_by_text("Тестовый ответ", exact=True).wait_for()
        assert state["verified"] and not errors
        print(engine.name, "OK", flush=True)
        browser.close()
