"""Run against isolated dashboard_test populated by tests/test_dashboard.py. Never use live credentials."""

import asyncio
from playwright.async_api import async_playwright
from fastapi import FastAPI
import httpx
from app import dashboard as d
from app.db import engine
from app.portal import router


async def main():
    assert engine.url.database == "dashboard_test"
    app = FastAPI()
    app.include_router(d.router)
    app.include_router(router)
    app.dependency_overrides[d.admin_uid] = lambda: 123
    async with (
        async_playwright() as p,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client,
    ):

        async def route(r):
            if r.request.url.endswith("/portal/session"):
                return await r.fulfill(
                    json={"admin": True, "uid": 123, "verified": True}
                )
            assert r.request.method == "GET"
            res = await client.get(r.request.url)
            assert res.status_code == 200, res.text[:100]
            await r.fulfill(body=res.content, headers=dict(res.headers))

        for browser in (p.webkit, p.chromium):
            b = await browser.launch()
            print(browser.name)
            page = await b.new_page(viewport={"width": 320, "height": 665})
            await page.route("**/*", route)
            page.on("pageerror", lambda e: print("error", e))
            await page.goto("https://example.org/admin")
            await page.wait_for_selector(".grid", timeout=7000)
            for section in [
                "overview",
                "users",
                "card/7",
                "payments",
                "tariffs",
                "jobs",
                "broadcasts",
                "squads",
                "log",
                "settings",
            ]:
                await page.evaluate("(hash) => { location.hash=hash }", section)
                await page.wait_for_selector("#view > *", timeout=4500)
                await page.wait_for_timeout(190)
                assert await page.evaluate("document.documentElement.scrollWidth===320")
                assert await page.locator("#view > *").count() > 0
                if section == "overview":
                    await page.screenshot(path=f".local/admin-{browser.name}.png")
                print(
                    browser.name,
                    section,
                    await page.evaluate("document.documentElement.scrollWidth"),
                )
            await page.close()
            await b.close()
    await engine.dispose()


asyncio.run(main())
