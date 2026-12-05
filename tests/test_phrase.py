"""Модель в чате: удачный ответ показываем, неудачный и недоступную модель заменяем шаблоном."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import app as app_module
from agent import llm, phrase
from agent.contracts import Answer, Context, Route
from agent.stand import StandClient

TOKEN = "Bearer header.eyJzdWJzY3JpYmVyX251bWJlciI6IjkwMDAwMDAwMDEifQ.sig"
PROFILE = json.loads((Path(__file__).parent / "fixtures/stand/9000000001.json").read_text(encoding="utf-8"))


def fake_llm(monkeypatch, reply=None, error=None, delay=0.0, finish="stop"):
    seen = []

    async def handler(request):
        seen.append(json.loads(request.content))
        if delay:
            await asyncio.sleep(delay)
        if error:
            return httpx.Response(error, text="fail")
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}, "finish_reason": finish}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 20}})

    client = llm.LLMClient(llm.LLMConfig(base_url="https://llm.test/v1", retries=0),
                           transport=httpx.MockTransport(handler))
    monkeypatch.setattr(llm, "_client", client)
    monkeypatch.setenv("LLM_PHRASE", "1")
    return seen


def chat(monkeypatch, tmp_path, message, profile=PROFILE):
    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    with TestClient(app_module.app) as tc:
        tc.app.state.stand = StandClient("https://stand.test", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=profile if r.url.path == "/profile" else {"results": []})))
        r = tc.post("/chat", json={"message": message}, headers={"Authorization": TOKEN})
    evs = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
    log = json.loads((tmp_path / "dialogs.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    return evs, log


def unpaid_profile():
    p = json.loads(json.dumps(PROFILE))
    p["regional_restriction"] = False
    p["roaming"]["status_id"] = 3
    for pack in p["billing"]["resourcePack"]:
        if pack["unit_name"] == "Гб":
            pack["volume"] = 0
    return p


def test_model_answer_is_shown_when_it_passes_checks(monkeypatch, tmp_path):
    good = "Абонплата пока не списалась. Пополните счёт хотя бы на 100,61 ₽ и включите-выключите авиарежим."
    seen = fake_llm(monkeypatch, reply=good)
    evs, log = chat(monkeypatch, tmp_path, "Не работает интернет", unpaid_profile())
    msg = evs[-1]
    assert msg["text"] == good and msg["buttons"][0]["amount"] == 100.61   # кнопку собрал код
    assert {"type": "status", "label": "Формулирую ответ…"} in evs
    assert log["phrase"] == "llm" and log["llm"]["total_tokens"] == 120
    sent = json.dumps(seen[0], ensure_ascii=False)
    assert "Bearer" not in sent and "9000000001" not in sent                 # токен и номер в модель не уходят


@pytest.mark.parametrize("kwargs,reason", [
    ({"reply": "Пополните на 150 ₽ и всё заработает."}, "template:number"),
    ({"error": 500}, "template:llm_error"),
    ({"reply": "Пополните на 100,61 ₽.", "finish": "length"}, "template:truncated"),
])
def test_bad_or_failed_model_falls_back_to_template(monkeypatch, tmp_path, kwargs, reason):
    fake_llm(monkeypatch, **kwargs)
    evs, log = chat(monkeypatch, tmp_path, "Не работает интернет", unpaid_profile())
    assert evs[-1]["text"].startswith("Абонплата не списана. Пополните баланс минимум на 100,61")
    assert log["phrase"].startswith(reason)


def test_slow_model_falls_back_to_template(monkeypatch):
    fake_llm(monkeypatch, reply="Ответ.", delay=0.5)
    monkeypatch.setenv("LLM_PHRASE_TIMEOUT", "0.05")
    meta = {}
    answer = Answer(route=Route.SOLVE, template_text="Баланс 212,40 ₽.")
    text = asyncio.run(phrase.phrase(Context(text="баланс", history=[], token=TOKEN), answer, meta))
    assert text == "Баланс 212,40 ₽." and meta["phrase"] == "template:timeout"


def test_model_is_off_by_default(monkeypatch):
    monkeypatch.delenv("LLM_PHRASE", raising=False)
    meta = {}
    answer = Answer(route=Route.SOLVE, template_text="Баланс 212,40 ₽.")
    assert asyncio.run(phrase.phrase(Context(text="баланс", history=[], token=TOKEN), answer, meta)) == answer.template_text
    assert meta["phrase"] == "template"


def test_lists_and_refusals_are_not_rephrased():
    assert not phrase.should_phrase(Answer(route=Route.SOLVE, template_text="Списания:\n20.11.2026 — 313 ₽"))
    assert not phrase.should_phrase(Answer(route=Route.CLARIFY, template_text="Подскажите, с чем помочь?"))
    assert not phrase.should_phrase(Answer(route=Route.SOLVE, template_text=""))
