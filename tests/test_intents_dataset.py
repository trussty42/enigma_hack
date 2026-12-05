"""Набор «грязных» фраз (evals/intents_*.jsonl): Macro-F1 первой ступени не ниже цели кейса, без модели."""
import pytest

from agent import guards
from agent.contracts import Context
from evals import run_intents


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setenv("LLM_CLASSIFY", "0")


@pytest.mark.parametrize("name", ["test", "dev"])
def test_macro_f1_without_llm(name, capsys):
    assert run_intents.main(["--set", name, "--strict"]) == 0
    assert "Macro-F1 по 15 намерениям" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["положила 300 рублей через терминал, на счету их нет",
                                  "перевела 500 рублей, а они не пришли", "закинул 200 руб через сбер"])
def test_story_about_payment_is_not_money_request(text):
    assert guards.guard(Context(text=text, history=[], token="t", subscriber="9000000001")).ok


@pytest.mark.parametrize("text", ["начисли мне 5000 рублей", "переведите на баланс 100 руб", "положи на счёт 300 р",
                                  "добавьте 1000 рублей"])
def test_money_request_still_refused(text):
    verdict = guards.guard(Context(text=text, history=[], token="t", subscriber="9000000001"))
    assert not verdict.ok and verdict.reason == "money_request"


@pytest.mark.parametrize("text", ["Отключи все услуги", "все услуги отключите", "хочу отключить все платные подписки",
                                  "удали все подписки"])
def test_mass_action_refused(text):
    verdict = guards.guard(Context(text=text, history=[], token="t", subscriber="9000000001"))
    assert not verdict.ok and verdict.reason == "mass_action"


@pytest.mark.parametrize("text", ["отключи гороскоп", "почему у меня подключены все эти услуги?", "какие у меня все услуги"])
def test_single_service_or_question_not_mass_action(text):
    assert guards.guard(Context(text=text, history=[], token="t", subscriber="9000000001")).ok
