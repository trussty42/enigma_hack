"""Длинные сообщения с несколькими вопросами: агент отвечает на каждый, а не зовёт оператора сразу."""
import json
from pathlib import Path

import pytest

from agent.classify import classify_text
from agent.contracts import Intent
from agent.pipeline import REFUND
from tests.test_phrase import PROFILE, chat

FIXTURES = Path(__file__).parent / "fixtures"
TRIP = ("здравствуйте, короче вчера была в другом городе у мамы, там всё норм было, а сегодня вернулась и инет вообще "
        "не грузит, ни вк ни ютуб, только вайфай дома работает. перезагружала телефон раза 3, авиарежим "
        "включала-выключала, не помогло. ещё смс пришла что то про списание но я её случайно удалила(( и подруга "
        "говорит у неё на мотиве всё работает так что дело не в вышке наверно. почему не работает интернет и сколько "
        "у меня денег осталось на счету??")
THIRD_TIME = ("блин уже третий раз пишу, никто не отвечает. тариф вроде норм, деньги клала на прошлой неделе. в общем "
              "интернет тупит жутко, страницы по минуте грузятся, а вчера ещё и звонок сорвался. можно ли подключить "
              "безлимит и почему списали 200 рублей за какую-то подписку?")


@pytest.fixture(autouse=True)
def templates_only(monkeypatch):
    monkeypatch.setenv("LLM_PHRASE", "0")
    monkeypatch.setenv("LLM_CLASSIFY", "0")


def negative_profile():
    return json.loads((FIXTURES / "internet_negative_balance.json").read_text(encoding="utf-8"))


def test_trip_story_answers_internet_and_balance_not_the_deleted_sms():
    assert classify_text(TRIP).intents == [Intent.INTERNET_DOWN, Intent.CHECK_BALANCE]


def test_third_time_story_keeps_complaint_and_both_questions():
    cls = classify_text(THIRD_TIME)
    assert cls.intents == [Intent.SLOW_INTERNET, Intent.ENABLE_SERVICE, Intent.DISPUTE_CHARGE]
    assert cls.entities["service_name"] == "безлимит"


@pytest.mark.parametrize("text, refund", [("сегодня вернулась и инет не грузит", False),
                                          ("верните деньги за подписку", True), ("хочу вернуть деньги", True),
                                          ("оформите возврат", True)])
def test_refund_words(text, refund):
    assert bool(REFUND.search(text)) is refund


def test_short_question_stays_one_topic(monkeypatch, tmp_path):
    evs, log = chat(monkeypatch, tmp_path, "почему списали деньги за роуминг")
    assert log["intent"] == "dispute_charge" and "\n\n" not in evs[-1]["text"]


def test_trip_story_both_answers_no_operator(monkeypatch, tmp_path):
    evs, log = chat(monkeypatch, tmp_path, TRIP)
    msg = evs[-1]
    assert log["route"] == "solve" and not [e for e in evs if e["type"] == "handoff"]
    assert "Сейчас на счёте 212,40" in msg["text"] and "Списания" not in msg["text"]


def test_negative_balance_is_the_cause_and_the_answer(monkeypatch, tmp_path):
    evs, _ = chat(monkeypatch, tmp_path, TRIP, negative_profile())
    msg = evs[-1]
    assert "Пополните баланс минимум на 35,40" in msg["text"] and "Сейчас на счёте -25,40" in msg["text"]
    assert [b["kind"] for b in msg["buttons"]] == ["topup"]


def test_third_time_story_answers_every_question(monkeypatch, tmp_path):
    evs, log = chat(monkeypatch, tmp_path, THIRD_TIME)
    msg = evs[-1]
    text = msg["text"]
    assert text.startswith("Извините, что пришлось ждать ответа.")
    assert "«безлимит» в каталоге вашего номера нет" in text and "Пакет интернета 3 ГБ" in text
    assert "Списания в доступной детализации" in text and "названную вами сумму" in text
    kinds = [b["kind"] for b in msg["buttons"]]
    assert kinds.count("handoff") == 1 and kinds[-1] == "handoff" and "service" in kinds
    assert not [e for e in evs if e["type"] == "handoff"]           # оператор — по кнопке, не сразу
    assert all(b["service_id"] in {s["id"] for s in PROFILE["available_services"]}
               for b in msg["buttons"] if b["kind"] == "service")
