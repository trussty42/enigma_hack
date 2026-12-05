"""Бэкенд агента: POST /chat (SSE), POST /chat/proactive, GET /health.

Запуск локально:  uvicorn agent.app:app --reload --port 8000   (из корня репозитория)
"""
from __future__ import annotations

import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import pipeline
from .llm import close_llm
from .contracts import Context, Message
from .rules.proactive import hint
from .stand import StandClient, StandError, subscriber_from_token

STAND_URL = os.getenv("STAND_URL", "https://hackathon.motivtelecom.ru")
LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))
STAND_TIMEOUT = float(os.getenv("STAND_TIMEOUT", "6"))

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("agent")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.stand = StandClient(STAND_URL, timeout=STAND_TIMEOUT)
    yield
    await app.state.stand.aclose()
    await close_llm()


app = FastAPI(title="Агент поддержки Мотива", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class HistoryItem(BaseModel):
    role: str
    content: str = Field(max_length=8000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[HistoryItem] = Field(default_factory=list, max_length=100)


def sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def write_log(record: dict[str, Any]) -> None:
    """Одна строка JSON на диалог: для метрик скорости, маршрутов и цены. Токен не пишем."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / "dialogs.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        log.warning("не удалось записать лог диалога")


def require_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer ") or len(authorization) < 20:
        raise HTTPException(status_code=401, detail="Нужен токен абонента: Authorization: Bearer <token>")
    return authorization


@app.post("/chat")
async def chat(body: ChatIn, authorization: str | None = Header(default=None)):
    token = require_token(authorization)
    ctx = Context(
        text=body.message.strip(),
        history=[Message(h.role, h.content) for h in body.history if h.role in ("user", "assistant")],
        token=token,
        subscriber=subscriber_from_token(token),
    )
    stand: StandClient = app.state.stand

    async def stream():
        t0 = time.perf_counter()
        meta: dict[str, Any] = {}
        first_ms: float | None = None
        n = 0
        try:
            async for event in pipeline.run(ctx, stand, meta):
                if first_ms is None:
                    first_ms = (time.perf_counter() - t0) * 1000
                n += 1
                yield sse(event)
        finally:
            write_log({
                "ts": time.time(),
                "first_event_ms": round(first_ms or 0, 1),
                "total_ms": round((time.perf_counter() - t0) * 1000, 1),
                "events": n,
                "message": ctx.text[:500],
                **meta,
            })

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/chat/proactive")
async def proactive(authorization: str | None = Header(default=None)):
    """Плашка на главной (бонус): {"title","text","message","button"} или null — по тому же движку регламента."""
    token = require_token(authorization)
    try:
        profile = await app.state.stand.profile(token)
    except StandError as exc:
        if exc.status in (401, 403):   # вход устарел — приложение попросит войти заново
            raise HTTPException(status_code=exc.status, detail="Проверьте вход в приложение") from exc
        return None                     # плашка необязательна: стенд не ответил — плашки нет
    return hint(profile)


@app.get("/health")
def health():
    return {"ok": True}
