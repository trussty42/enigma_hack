"""Меню тем с «Нет моего вопроса», свой номер, роуминг, денежный сленг."""
import json
from pathlib import Path

import httpx
import pytest

from agent.classify import classify_text
from agent.contracts import Intent, Topic
from agent.rules.roaming import roaming_answer, roaming_status
from tests.test_phrase import chat

PROFILE = json.loads((Path(__file__).parent / "fixtures/stand/9000000001.json").read_text(encoding="utf-8"))
KB = [{"title": "Роуминг", "section": "Поездки", "text": "Подключите роуминг до поездки.\nЦены — в приложении.", "url": None}]


def without_roaming():
    p = json.loads(json.dumps(PROFILE))
    p["billing"]["services"]["service"] = [s for s in p["billing"]["services"]["service"] if "оуминг" not in s["fullName"]]
    for s in p["available_services"]:
        if s["name"] == "Роуминг":
            s["can_activate"], s["can_deactivate"] = True, False
    return p


@pytest.mark.parametrize("text", ["какой у меня номер", "какой номер телефона у меня", "мой номер", "напомни мой номер"])
def test_my_number_phrases(text):
    assert classify_text(text).entities.get("my_number") is True


@pytest.mark.parametrize("text", ["как перенести номер", "заблокировать номер", "мой номер 9000000001, какой баланс?"])
def test_not_my_number(text):
    assert "my_number" not in classify_text(text).entities


def test_my_number_answer(monkeypatch, tmp_path):
    evs, log = chat(monkeypatch, tmp_path, "какой номер телефона у меня")
    assert evs[-1]["text"] == "Ваш номер: +7 900 000-00-01." and "buttons" not in evs[-1]


@pytest.mark.parametrize("text,intents", [
    ("я в турции не работает связь", [Intent.ROAMING, Intent.NO_CONNECTION]),
    ("в Турции не работает интернет", [Intent.ROAMING, Intent.INTERNET_DOWN]),
    ("поеду в казахстан что с интернетом", [Intent.ROAMING]),
    ("почему списали деньги за роуминг", [Intent.DISPUTE_CHARGE, Intent.ROAMING]),
])
def test_roaming_phrases(text, intents):
    assert classify_text(text).intents == intents


@pytest.mark.parametrize("text", ["сколько зелени на балике", "сколько деревянных осталось", "бабосы есть?"])
def test_money_slang(text):
    assert classify_text(text).intents == [Intent.CHECK_BALANCE]


def test_roaming_connected_with_kb():
    answer = roaming_answer(PROFILE, KB)
    assert roaming_status(PROFILE) is True
    assert "подключена" in answer.template_text and "Подключите роуминг до поездки." in answer.template_text
    assert [(b["kind"], b["action"]) for b in answer.buttons] == [("service", "deactivate")]


def test_roaming_not_connected_offers_activation_and_operator_without_kb():
    answer = roaming_answer(without_roaming(), [])
    assert "не подключена" in answer.template_text
    assert [b["kind"] for b in answer.buttons] == ["service", "handoff"] and answer.buttons[0]["action"] == "activate"


def test_roaming_problem_abroad_never_offers_to_disable():
    answer = roaming_answer(PROFILE, KB, problem=True)
    assert [b["kind"] for b in answer.buttons] == ["handoff"]


@pytest.mark.parametrize("text", ["Нет моего вопроса", "другой вопрос"])
def test_other_question(monkeypatch, tmp_path, text):
    evs, log = chat(monkeypatch, tmp_path, text)
    assert log["route"] == "clarify" and [b["kind"] for b in evs[-1]["buttons"]] == ["handoff"]


def test_topic_menu_ends_with_other_question(monkeypatch, tmp_path):
    evs, _ = chat(monkeypatch, tmp_path, "Здравствуйте")
    labels = [b["label"] for b in evs[-1]["buttons"]]
    assert labels[-1] == "Нет моего вопроса" and "Не работает интернет" in labels and len(labels) == 3
