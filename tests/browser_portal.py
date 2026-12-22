"""Optional local smoke test using only intercepted pages, responses and clipboard."""

from pathlib import Path
from playwright.sync_api import sync_playwright

site = Path("app/site")
with sync_playwright() as pw:
    for engine in [pw.webkit, pw.chromium]:
        b = engine.launch()
        p = b.new_page(viewport={"width": 320, "height": 740}, is_mobile=True)
        p.set_default_timeout(3500)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        logged = False

        def route(r):
            path = r.request.url.split(".invalid/")[-1].split("?")[0]
            if not path:
                return r.fulfill(path=site / "index.html")
            if path.startswith("portal/static/"):
                filename = path.split("/")[-1]
                return r.fulfill(
                    path=Path("assets/banners/hero.jpg")
                    if filename == "hero.jpg"
                    else site / filename
                )
            if path == "portal/session":
                return r.fulfill(json={"uid": 3, "name": "<Test>"} if logged else {})
            if path == "portal/info":
                return r.fulfill(
                    json=dict(
                        plans=[
                            dict(
                                id=1,
                                period_days=30,
                                price=15000,
                                devices=1,
                                max_devices=4,
                                extra_price=6000,
                            )
                        ],
                        trial=72,
                        links={},
                        accepted=True,
                    )
                )
            if path == "portal/history":
                return r.fulfill(json=[])
            if path == "portal/subscription":
                return r.fulfill(
                    json=dict(
                        active=True,
                        devices=1,
                        expires_at="2031-02-13T04:05:11Z",
                        list=[dict(name="Телефон", key="id")],
                        traffic=456,
                        url="https://example.invalid/",
                        slot=6000,
                        max_devices=4,
                    )
                )
            if path == "shop/checkout":
                assert r.request.post_data_json["amount"] == 21000
                return r.fulfill(status=409, json={"detail": "⏳ Ожидание VPN"})
            return r.abort()

        p.route("**/*", route)
        for logged in [False, True]:
            print(engine.name, logged)
            p.goto("https://example.invalid/")
            p.wait_for_selector("#os")
            for width in [320, 360, 768, 1280]:
                p.set_viewport_size({"width": width, "height": 800})
                assert p.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                ), width

            if logged:
                p.set_viewport_size({"width": 320, "height": 800})
                p.evaluate(
                    'Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>window.testCopy=text}})'
                )
                p.locator("[data-act=copy]").first.click()
                assert p.evaluate("window.testCopy") == "https://example.invalid/"
                p.locator('[data-act="plan:1"]').click()
                p.locator("[data-act=plus]").click()
                assert "210" in p.locator("#total").text_content()
                print(engine.name, "pay", flush=True)
                p.locator("[data-act=pay]").click()
                p.get_by_text("⏳ Ожидание VPN").wait_for()
            assert not errors, errors
        print(engine.name, "OK", flush=True)
        p.close()
        b.close()
