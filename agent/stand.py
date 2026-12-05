"""Клиент стенда Мотива для агента.

Агенту разрешено только ЧИТАТЬ: профиль абонента и базу знаний. Всё, что меняет данные
(услуги, оплата), делает приложение после нажатия и кода от человека; передачу оператору
приложение тоже вызывает само по событию `handoff`. Любой другой путь клиент отклоняет
до отправки запроса — так случайный вызов не попадёт в журнал стенда.

Токен абонента пробрасывается как есть: стенд сам знает номер, параметра «номер» в API нет.
"""
from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import httpx

# (метод, путь) — исчерпывающий список. Расширять только по решению команды.
ALLOWED: frozenset[tuple[str, str]] = frozenset({
    ("GET", "/profile"),
    ("GET", "/kb/search"),
})


class ForbiddenStandCall(RuntimeError):
    """Попытка вызвать метод стенда, который агенту запрещён."""


class StandError(Exception):
    """Ошибка стенда: {"code", "message"}; message можно показать абоненту."""

    def __init__(self, status: int, body: dict[str, Any] | None = None):
        body = body or {}
        self.status = status
        self.code = body.get("code")
        self.body = body
        super().__init__(body.get("message") or f"Стенд ответил {status}")


class StandClient:
    def __init__(self, base_url: str, *, timeout: float = 6.0, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout, connect=3.0),
            transport=transport,
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, token: str, **kw: Any) -> Any:
        if (method, path) not in ALLOWED:
            raise ForbiddenStandCall(f"{method} {path} агенту запрещён")
        if not token.startswith("Bearer "):
            raise StandError(401, {"message": "Нужно войти в приложение заново"})
        headers = {"Authorization": token}
        # Чтение идемпотентно: один повтор при сетевой ошибке или таймауте.
        for attempt in (1, 2):
            try:
                r = await self._client.request(method, path, headers=headers, **kw)
                break
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 2:
                    raise StandError(503, {"message": "Биллинг сейчас не отвечает, попробуйте через минуту"})
                await asyncio.sleep(0.2)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise StandError(r.status_code, data if isinstance(data, dict) else {})
        return data

    async def profile(self, token: str) -> dict[str, Any]:
        return await self._request("GET", "/profile", token)

    async def kb_search(self, token: str, q: str, limit: int = 5) -> list[dict[str, Any]]:
        q = q.strip()[:500]
        if len(q) < 2:
            return []
        data = await self._request("GET", "/kb/search", token, params={"q": q, "limit": max(1, min(limit, 20))})
        return data.get("results", []) if isinstance(data, dict) else []


def subscriber_from_token(token: str) -> str | None:
    """Номер абонента из JWT (поле subscriber_number). Подпись не проверяем — это делает стенд."""
    try:
        jwt = token.split(" ", 1)[1] if token.startswith("Bearer ") else token
        payload = jwt.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        num = data.get("subscriber_number")
        return str(num) if num else None
    except (IndexError, ValueError, AttributeError):
        return None
