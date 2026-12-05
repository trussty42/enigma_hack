"""Вторая ступень классификатора: модель зовём только для неузнанных фраз, её ответ проверяем."""
import asyncio
import json

import httpx
import pytest

from agent import classify_llm, llm
from agent.classify import classify_text
from agent.contracts import Classification, Context, Intent, Message, Topic
from tests.test_phrase import chat


def ctx(text, history=()):
    return Context(text=text, history=list(history), token="Bearer x", subscriber="9000000001")


def fake_llm(monkeypatch, classify=None, phrase=None, error=None, delay=0.0):
    """Модель-заглушка: на запрос классификатора отвечает classify, на переформулировку — phrase."""
    seen = []

    async def handler(request):
        body = json.loads(request.content)
        is_classify = "Метки намерений" in body["messages"][0]["content"]
        seen.append(("classify" if is_classify else "phrase", body))
        if delay:
            await asyncio.sleep(delay)
        if error:
            return httpx.Response(error, text="fail")
        reply = classify if is_classify else phrase
        content = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 300, "completion_tokens": 20}})

    monkeypatch.setattr(llm, "_client", llm.LLMClient(llm.LLMConfig(base_url="https://llm.test/v1", retries=0),
                                                      transport=httpx.MockTransport(handler)))
    monkeypatch.setenv("LLM_CLASSIFY", "1")
    monkeypatch.setenv("LLM_PHRASE", "0")
    return seen


def test_model_is_asked_only_when_regexes_fail(monkeypatch):
    monkeypatch.setenv("LLM_CLASSIFY", "1")
    assert not classify_llm.should_try(classify_text("скок бабок на балике"), "скок бабок на балике")
    assert not classify_llm.should_try(classify_text("Здравствуйте"), "Здравствуйте")
    assert classify_llm.should_try(classify_text("что у меня с деньгами"), "что у меня с деньгами")
    monkeypatch.setenv("LLM_CLASSIFY", "0")
    assert not classify_llm.should_try(classify_text("что у меня с деньгами"), "что у меня с деньгами")


@pytest.mark.parametrize("data,topic,intents,entities", [
    ({"topic": "motiv", "intents": ["check_balance"]}, Topic.MOTIV, [Intent.CHECK_BALANCE], {}),
    ({"topic": "motiv", "intents": ["dispute_charge", "roaming", "tariff_info"]}, Topic.MOTIV,
     [Intent.DISPUTE_CHARGE, Intent.ROAMING], {}),
    ({"topic": "motiv", "intents": ["перевести 500 ₽", "check_balance"]}, Topic.MOTIV, [Intent.CHECK_BALANCE], {}),
    ({"topic": "motiv", "intents": []}, Topic.UNCLEAR, [], {}),
    ({"topic": "offtopic", "intents": ["check_balance"], "operator": True}, Topic.OFFTOPIC, [], {}),
    ({"topic": "motiv", "intents": [], "operator": True}, Topic.MOTIV, [Intent.OTHER], {"operator": True}),
    ({"topic": "motiv", "intents": ["disable_service"], "service_name": "Гороскоп!"}, Topic.MOTIV,
     [Intent.DISABLE_SERVICE], {"service_name": "гороскоп"}),
    ({"topic": "motiv", "intents": ["check_balance"], "service_name": "гороскоп", "amount": 999}, Topic.MOTIV,
     [Intent.CHECK_BALANCE], {}),
])
def test_model_answer_is_checked(data, topic, intents, entities):
    cls = classify_llm.parse(data)
    assert (cls.topic, cls.intents, cls.entities, cls.stage) == (topic, intents, entities, "llm")


@pytest.mark.parametrize("data", [{"topic": "погода"}, {"topic": "motiv", "intents": "check_balance"}])
def test_bad_model_answer_raises(data):
    with pytest.raises(llm.LLMError):
        classify_llm.parse(data)


def test_previous_question_goes_to_model_as_context(monkeypatch):
    seen = fake_llm(monkeypatch, classify={"topic": "motiv", "intents": ["roaming"]})
    history = [Message("user", "Как работает роуминг?"), Message("assistant", "В роуминге …")]
    fast = classify_text("А в Анталье?")
    assert fast.topic is Topic.OFFTOPIC
    cls = asyncio.run(classify_llm.refine(ctx("А в Анталье?", history), fast))
    assert cls.intents == [Intent.ROAMING]
    prompt = seen[0][1]["messages"][-1]["content"]
    assert "Как работает роуминг?" in prompt and "А в Анталье?" in prompt


@pytest.mark.parametrize("kwargs,reason", [
    ({"classify": "не знаю"}, "fast:llm_error"),
    ({"error": 500}, "fast:llm_error"),
    ({"classify": {"topic": "motiv", "intents": ["check_balance"]}, "delay": 0.5}, "fast:timeout"),
])
def test_failed_model_keeps_fast_result(monkeypatch, kwargs, reason):
    fake_llm(monkeypatch, **kwargs)
    monkeypatch.setenv("LLM_CLASSIFY_TIMEOUT", "0.2")
    fast = Classification(topic=Topic.UNCLEAR, confidence=0.3)
    meta = {}
    assert asyncio.run(classify_llm.refine(ctx("что у меня с деньгами"), fast, meta)) is fast
    assert meta["classify"] == reason


def test_chat_dirty_message_answered_from_stand(monkeypatch, tmp_path):
    """«что у меня с деньгами» → модель: баланс → ответ собирает код из профиля (число — со стенда)."""
    seen = fake_llm(monkeypatch, classify={"topic": "motiv", "intents": ["check_balance"]})
    evs, log = chat(monkeypatch, tmp_path, "что у меня с деньгами")
    assert [p for p, _ in seen] == ["classify"]
    assert log["intent"] == "check_balance" and log["stage"] == "llm" and log["classify"] == "llm"
    assert "Разбираю вопрос…" in [e.get("label") for e in evs if e["type"] == "status"]
    assert any(e["type"] in ("message", "card") for e in evs)


def test_chat_model_down_asks_to_clarify(monkeypatch, tmp_path):
    fake_llm(monkeypatch, error=500)
    evs, log = chat(monkeypatch, tmp_path, "что у меня с деньгами")
    assert log["route"] == "clarify" and log["classify"] == "fast:llm_error"


def test_model_cannot_call_motiv_words_offtopic(monkeypatch):
    """Первая ступень нашла слова про связь и деньги («непонятно») — ответ модели «постороннее» не принимаем."""
    fake_llm(monkeypatch, classify={"topic": "offtopic", "intents": []})
    fast = Classification(topic=Topic.UNCLEAR, confidence=0.3)
    meta = {}
    assert asyncio.run(classify_llm.refine(ctx("что-то с балансом странное"), fast, meta)) is fast
    assert meta["classify"] == "fast:llm_offtopic"


def test_model_offtopic_accepted_when_fast_also_offtopic(monkeypatch):
    fake_llm(monkeypatch, classify={"topic": "offtopic", "intents": []})
    fast = Classification(topic=Topic.OFFTOPIC, confidence=0.6)
    assert asyncio.run(classify_llm.refine(ctx("чё посмотреть вечерком"), fast)).topic is Topic.OFFTOPIC


def test_model_balance_with_topup_words_gets_topup(monkeypatch):
    fake_llm(monkeypatch, classify={"topic": "motiv", "intents": ["check_balance"]})
    cls = asyncio.run(classify_llm.refine(ctx("а мне на абонентку денег хватает вообще"), Classification(topic=Topic.UNCLEAR)))
    assert cls.intents == [Intent.CHECK_BALANCE] and cls.entities.get("topup") is True
