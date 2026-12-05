import asyncio
import json
from decimal import Decimal

import httpx
import pytest

from agent.llm import LLMClient, LLMConfig, LLMError, parse_json_object, track_usage


def ok(text="Привет", prompt=10, completion=5, finish="stop"):
    return httpx.Response(200, json={
        "model": "GigaChat-2",
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": finish}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion},
    })


def make(handler, **cfg):
    config = LLMConfig(base_url="https://llm.test/v1", retries=1, **cfg)
    return LLMClient(config, transport=httpx.MockTransport(handler))


MSG = [{"role": "user", "content": "Привет"}]


def test_chat_sends_model_and_returns_text():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("Authorization")
        return ok("  Здравствуйте!  ")

    res = asyncio.run(make(handler, model="GigaChat-2").chat(MSG))
    assert res.text == "Здравствуйте!"
    assert seen["url"] == "https://llm.test/v1/chat/completions"
    assert seen["body"]["model"] == "GigaChat-2" and seen["body"]["messages"] == MSG
    assert seen["auth"] is None          # без ключа заголовок не шлём (gpt2giga сам авторизуется)


def test_api_key_goes_to_header():
    seen = {}
    client = make(lambda r: seen.setdefault("auth", r.headers.get("Authorization")) and ok(), api_key="k")
    asyncio.run(client.chat(MSG))
    assert seen["auth"] == "Bearer k"


def test_usage_and_cost_accumulate_per_dialog():
    client = make(lambda r: ok(prompt=1000, completion=200),
                  price_in_per_1m=Decimal("100"), price_out_per_1m=Decimal("500"))

    async def dialog():
        usage = track_usage()
        await client.chat(MSG, purpose="classify")
        await client.chat(MSG, purpose="phrase")
        return usage

    u = asyncio.run(dialog())
    assert (u.calls, u.prompt_tokens, u.completion_tokens, u.total_tokens) == (2, 2000, 400, 2400)
    assert u.cost_rub == Decimal("0.4")   # 2000*100/1e6 + 400*500/1e6
    assert u.by_purpose == {"classify": 1200, "phrase": 1200}
    assert u.as_log()["cost_rub"] == "0.4000"


def test_retry_on_5xx_then_success():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503, text="busy") if len(calls) == 1 else ok("готово")

    assert asyncio.run(make(handler).chat(MSG)).text == "готово"
    assert len(calls) == 2


def test_network_error_becomes_llm_error():
    def handler(request):
        raise httpx.ConnectError("нет сети")

    with pytest.raises(LLMError):
        asyncio.run(make(handler).chat(MSG))


def test_client_error_is_not_retried():
    calls = []
    with pytest.raises(LLMError):
        asyncio.run(make(lambda r: calls.append(1) or httpx.Response(401, text="bad key")).chat(MSG))
    assert len(calls) == 1


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_answer_is_error(text):
    with pytest.raises(LLMError):
        asyncio.run(make(lambda r: ok(text)).chat(MSG))


def test_broken_format_is_error():
    with pytest.raises(LLMError):
        asyncio.run(make(lambda r: httpx.Response(200, json={"oops": 1})).chat(MSG))


def test_chat_json_parses_fenced_json():
    client = make(lambda r: ok('```json\n{"topic": "motiv", "intents": ["roaming"]}\n```'))
    assert asyncio.run(client.chat_json(MSG)) == {"topic": "motiv", "intents": ["roaming"]}


@pytest.mark.parametrize("text", ["нет json", "{битый", "[1, 2]"])
def test_parse_json_object_rejects_garbage(text):
    with pytest.raises(LLMError):
        parse_json_object(text)


def test_concurrency_limit_queues_requests():
    active, peak = 0, 0

    async def run():
        nonlocal active, peak

        async def handler(request):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return ok()

        client = LLMClient(LLMConfig(base_url="https://llm.test/v1", max_concurrency=1),
                           transport=httpx.MockTransport(handler))
        await asyncio.gather(*(client.chat(MSG) for _ in range(3)))

    asyncio.run(run())
    assert peak == 1
