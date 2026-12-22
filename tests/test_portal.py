from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock

import httpx
import pyotp
import pytest
from fastapi import FastAPI

from app import portal, portal_auth as auth


class Store(dict):
    async def get(self, k):
        return dict.get(self, k)

    async def delete(self, k):
        self.pop(k, None)

    async def getdel(self, k):
        return self.pop(k, None)

    async def set(self, k, v, ex, nx=False):
        if nx and k in self:
            return False
        self[k] = v
        return True

    async def incr(self, k):
        self[k] = dict.get(self, k, 0) + 1
        return self[k]

    async def expire(self, k, v):
        pass


@pytest.mark.asyncio
async def test_portal_security(monkeypatch):
    app = FastAPI()
    app.include_router(portal.router)
    app.get("/private")(auth.admin_uid)
    base = "https://portal.example.org"
    monkeypatch.setenv("SITE_URL", base)
    monkeypatch.setenv("ADMIN_URL", base)
    monkeypatch.setenv("TELEGRAM_CLIENT_ID", "123")
    monkeypatch.setenv("TELEGRAM_CLIENT_SECRET", "test")
    secret = pyotp.random_base32()
    monkeypatch.setenv("ADMIN_TOTP_123", secret)
    monkeypatch.setattr(auth, "admins", {123})
    store = Store()
    monkeypatch.setattr(auth, "redis", store)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=base
    ) as c:
        assert (await c.get("/portal/qr")).status_code == 401
        r = await c.get("/portal/login?admin=1")
        q = parse_qs(urlsplit(r.headers["location"]).query)
        assert q["code_challenge_method"] == ["S256"]
        state = q["state"][0]
        assert "oidc:" + state in store
        assert (await c.get("/portal/callback?state=no")).headers[
            "location"
        ] == "/?error=login"
        mock = AsyncMock()
        mock.__aenter__.return_value.post.return_value = httpx.Response(
            200, json={"id_token": "test"}, request=httpx.Request("POST", base)
        )
        monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kw: mock)
        monkeypatch.setattr(auth, "verify", lambda _: {"id": 123, "name": "X"})
        register = AsyncMock()
        monkeypatch.setattr(auth.core, "register", register)
        assert (await c.get("/portal/callback?state=" + state + "&code=ok")).headers[
            "location"
        ] == "/admin"
        assert "oidc:" + state not in store
        register.assert_awaited_once_with(123, None)
        assert (await c.get("/private")).status_code == 403
        user = (await c.get("/portal/session")).json()
        code = {"code": pyotp.TOTP(secret).now()}
        assert (await c.post("/portal/totp", json=code)).status_code == 403
        c.headers.update({"Origin": base, "X-CSRF-Token": user["csrf"]})
        assert (await c.post("/portal/totp", json=code)).status_code == 200
        assert (await c.get("/private")).json() == 123
        assert (await c.post("/portal/totp", json=code)).status_code == 403
        assert (await c.post("/portal/logout")).status_code == 200
        assert (await c.get("/private")).status_code == 401


@pytest.mark.asyncio
async def test_blocked_no_disclosure(monkeypatch):
    app = FastAPI()
    app.include_router(portal.router)
    monkeypatch.setattr(auth, "identity", AsyncMock(return_value={"uid": 12}))
    monkeypatch.setattr(
        portal, "account", AsyncMock(return_value={"notice": "Блокировка"})
    )
    sync = AsyncMock()
    monkeypatch.setattr(portal.core, "sync", sync)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://example.org"
    ) as c:
        for path in ["subscription", "qr", "history"]:
            assert (await c.get("/portal/" + path)).status_code == 403
    sync.assert_not_called()
