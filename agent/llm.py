"""Клиент модели (Данил). OpenAI-совместимый /chat/completions — у нас это прокси gpt2giga к GigaChat-2.

Что даёт остальным модулям:
    text = (await get_llm().chat(messages, purpose="phrase")).text      — обычный ответ
    data = await get_llm().chat_json(messages, purpose="classify")       — ответ-JSON (вторая ступень классификатора)

Правила:
- Модель меняется в .env (LLM_BASE_URL, LLM_API_KEY, LLM_MODEL), код не трогаем.
- Любая проблема с моделью → LLMError. Вызывающий код ОБЯЗАН поймать её и показать шаблон (Answer.template_text):
  абонент не должен ждать модель или видеть её ошибку.
- Токен абонента и его номер в модель не передаём.
- Токены и цена считаются на каждый вызов и копятся на диалог (track_usage) — для лога и расчёта экономики.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

import httpx

log = logging.getLogger("agent.llm")


class LLMError(RuntimeError):
    """Модель недоступна, ответила ошибкой, пустотой или не тем форматом. Показываем шаблон."""


# --- настройки ------------------------------------------------------------------------------

@dataclass(frozen=True)
class LLMConfig:
    base_url: str = "http://localhost:8090/v1"
    api_key: str = ""
    model: str = "GigaChat-2"
    timeout: float = 8.0               # секунд на один запрос; дольше абонент ждать не должен
    retries: int = 1                   # повтор при сетевой ошибке, 429 и 5xx
    max_concurrency: int = 1           # GigaChat для физлиц ≈ 1 поток: остальные ждут в очереди
    # Цена за 1 млн токенов, ₽ (из тарифов GigaChat на дату защиты). 0 — не считать.
    price_in_per_1m: Decimal = Decimal("0")
    price_out_per_1m: Decimal = Decimal("0")

    @classmethod
    def from_env(cls) -> "LLMConfig":
        env = os.getenv
        return cls(
            base_url=(env("LLM_BASE_URL") or cls.base_url).rstrip("/"),
            api_key=env("LLM_API_KEY", ""),
            model=env("LLM_MODEL") or cls.model,
            timeout=float(env("LLM_TIMEOUT", "8")),
            retries=int(env("LLM_RETRIES", "1")),
            max_concurrency=max(1, int(env("LLM_MAX_CONCURRENCY", "1"))),
            price_in_per_1m=Decimal(env("LLM_PRICE_IN_PER_1M", "0") or "0"),
            price_out_per_1m=Decimal(env("LLM_PRICE_OUT_PER_1M", "0") or "0"),
        )


# --- учёт токенов ---------------------------------------------------------------------------

@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    llm_ms: float = 0.0
    cost_rub: Decimal = Decimal("0")
    by_purpose: dict[str, int] = field(default_factory=dict)   # сколько токенов ушло на phrase/classify/kb/...

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, other: "Usage", purpose: str) -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.calls += other.calls
        self.llm_ms += other.llm_ms
        self.cost_rub += other.cost_rub
        self.by_purpose[purpose] = self.by_purpose.get(purpose, 0) + other.total_tokens

    def as_log(self) -> dict[str, Any]:
        """Для строки лога диалога (logs/dialogs.jsonl)."""
        d = asdict(self)
        d["total_tokens"] = self.total_tokens
        d["llm_ms"] = round(self.llm_ms, 1)
        d["cost_rub"] = str(self.cost_rub.quantize(Decimal("0.0001")))
        return d


_dialog_usage: ContextVar[Usage | None] = ContextVar("dialog_usage", default=None)


def track_usage() -> Usage:
    """Начать учёт токенов для текущего диалога. Вызвать в начале обработки сообщения,
    потом положить usage.as_log() в лог. Все вызовы модели в этом контексте (и в задачах,
    созданных после) прибавятся к этому объекту."""
    usage = Usage()
    _dialog_usage.set(usage)
    return usage


@dataclass
class LLMResult:
    text: str
    usage: Usage
    finish_reason: str | None
    model: str


# --- клиент ---------------------------------------------------------------------------------

class LLMClient:
    def __init__(self, config: LLMConfig | None = None, *, transport: httpx.AsyncBaseTransport | None = None):
        self.config = config or LLMConfig.from_env()
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        self._client = httpx.AsyncClient(
            base_url=self.config.base_url,
            timeout=httpx.Timeout(self.config.timeout, connect=3.0),
            headers=headers,
            transport=transport,
        )
        self._sem = asyncio.Semaphore(self.config.max_concurrency)

    async def aclose(self) -> None:
        await self._client.aclose()

    def _cost(self, prompt: int, completion: int) -> Decimal:
        c = self.config
        return (Decimal(prompt) * c.price_in_per_1m + Decimal(completion) * c.price_out_per_1m) / Decimal(1_000_000)

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: str = "other",
        temperature: float = 0.2,
        max_tokens: int = 400,
    ) -> LLMResult:
        """Один ответ модели. Пустой ответ, ошибка или таймаут → LLMError."""
        body = {"model": self.config.model, "messages": messages,
                "temperature": temperature, "max_tokens": max_tokens, "stream": False}
        t0 = time.perf_counter()
        data = await self._post_with_retry(body)
        ms = (time.perf_counter() - t0) * 1000

        try:
            choice = data["choices"][0]
            text = (choice.get("message") or {}).get("content") or ""
            finish = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMError(f"неожиданный формат ответа модели: {str(data)[:200]}") from e

        u = data.get("usage") or {}
        prompt, completion = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
        usage = Usage(prompt_tokens=prompt, completion_tokens=completion, calls=1, llm_ms=ms,
                      cost_rub=self._cost(prompt, completion))
        total = _dialog_usage.get()
        if total is not None:
            total.add(usage, purpose)
        log.info("llm %s: %d+%d токенов, %.0f мс, finish=%s", purpose, prompt, completion, ms, finish)

        if not text.strip():
            raise LLMError("модель вернула пустой ответ")
        return LLMResult(text=text.strip(), usage=usage, finish_reason=finish, model=data.get("model") or self.config.model)

    async def chat_json(self, messages: list[dict[str, str]], *, purpose: str = "classify",
                        max_tokens: int = 300) -> dict[str, Any]:
        """Ответ модели как JSON-объект (модель просим ответить только JSON). Не JSON → LLMError."""
        res = await self.chat(messages, purpose=purpose, temperature=0.0, max_tokens=max_tokens)
        return parse_json_object(res.text)

    async def _post_with_retry(self, body: dict[str, Any]) -> dict[str, Any]:
        last: Exception | None = None
        async with self._sem:
            for attempt in range(self.config.retries + 1):
                if attempt:
                    await asyncio.sleep(0.3 * attempt)
                try:
                    r = await self._client.post("/chat/completions", json=body)
                except (httpx.TransportError, httpx.TimeoutException) as e:
                    last = LLMError(f"модель не отвечает ({self.config.base_url}): {type(e).__name__}")
                    continue
                if r.status_code == 429 or r.status_code >= 500:
                    last = LLMError(f"модель ответила {r.status_code}: {r.text[:200]}")
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"модель ответила {r.status_code}: {r.text[:200]}")
                try:
                    return r.json()
                except ValueError as e:
                    raise LLMError("модель вернула не JSON") from e
        raise last or LLMError("модель не отвечает")


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_json_object(text: str) -> dict[str, Any]:
    """Достаёт JSON-объект из ответа модели: снимает ```json-обёртку, берёт первый {...}."""
    s = _FENCE.sub("", text.strip())
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(f"в ответе модели нет JSON: {text[:200]}")
    try:
        data = json.loads(s[start:end + 1])
    except ValueError as e:
        raise LLMError(f"модель вернула битый JSON: {text[:200]}") from e
    if not isinstance(data, dict):
        raise LLMError("модель вернула JSON, но не объект")
    return data


# --- общий экземпляр ------------------------------------------------------------------------

_client: LLMClient | None = None


def get_llm() -> LLMClient:
    """Один клиент на процесс (keep-alive соединения к прокси)."""
    global _client
    if _client is None:
        _client = LLMClient()
    return _client


async def close_llm() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
