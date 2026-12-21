"""Remnawave backend-contract 2.7.2, UUID variant."""

import asyncio
import httpx
from .config import env
from .db import Problem


async def request(method, path, body=None):
    async with httpx.AsyncClient(
        base_url=env("REMNAWAVE_URL").rstrip("/") + "/api/",
        headers={"Authorization": "Bearer " + env("REMNAWAVE_TOKEN")},
        timeout=8,
        trust_env=False,
    ) as client:
        for i in range(3):
            try:
                r = await client.request(method, path, json=body)
                if method == "GET" and r.status_code == 404:
                    return None
                r.raise_for_status()
                return r.json()["response"]
            except (httpx.HTTPError, ValueError, KeyError):
                if method != "GET" or i == 2:
                    raise Problem(
                        "Панель VPN временно недоступна. Попробуйте позже."
                    ) from None
                await asyncio.sleep(0.2 * 2**i)


async def find(uid, remote=None):
    if remote:
        row = await request("GET", f"users/{remote}")
        if not row or row["uuid"] != remote or row["telegramId"] != uid:
            raise Problem("Привязка VPN требует проверки поддержкой.")
        return row
    rows = await request("GET", f"users/by-telegram-id/{uid}")
    if rows is None:
        raise Problem("Панель не подтвердила поиск пользователя.")
    if (
        not isinstance(rows, list)
        or len(rows) > 1
        or rows
        and rows[0]["telegramId"] != uid
    ):
        raise Problem("Требуется проверка привязки аккаунта.")
    return rows[0] if rows else None


async def squads():
    data = await request("GET", "internal-squads")
    if not data or data["total"] != len(data["internalSquads"]):
        raise Problem("Панель вернула неполный список сквадов.")
    return data["internalSquads"]


async def write(uid, remote, **body):
    if remote:
        return await request("PATCH", "users", dict(body, uuid=remote))
    return await request(
        "POST", "users", dict(body, username=f"tg_{uid}", telegramId=uid)
    )


async def devices(remote):
    data = await request("GET", f"hwid/devices/{remote}")
    if data is None:
        raise Problem("Панель не поддерживает список устройств.")
    return data["devices"]


async def unlink(remote, hwid):
    await request("POST", "hwid/devices/delete", {"userUuid": remote, "hwid": hwid})
