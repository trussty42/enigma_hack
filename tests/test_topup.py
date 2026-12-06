"""«Сколько пополнить, чтобы хватило»: сумму считает код (абонплата − баланс + 0,01 ₽), кнопка — на эту сумму."""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from agent.classify import classify_text
from agent.contracts import Intent
from agent.rules.account import topup_advice

PROFILE = json.loads((Path(__file__).parent / "fixtures/stand/9000000001.json").read_text(encoding="utf-8"))


def profile(balance=None, left=None, abon=None):
    p = json.loads(json.dumps(PROFILE))
    if balance is not None:
        p["billing"]["balance"] = [{"type_id": 1, "type_name": "Основной баланс", "sum": balance}]
    if left is not None:
        p["payment_limit"]["left_rub"] = left
    if abon is not None:
        p["roaming"]["tariff"]["constructor"]["abon"] = abon
    return p


@pytest.mark.parametrize("text", [
    "сколько нужно пополнить баланс чтобы хватило денег", "сколько не хватает денег", "сколько доплатить",
    "хватит ли денег на абонплату", "скок закинуть на балик", "на сколько пополнить баланс",
])
def test_topup_questions(text):
    cls = classify_text(text)
    assert cls.intents == [Intent.CHECK_BALANCE] and cls.entities.get("topup") is True


@pytest.mark.parametrize("text", ["какой у меня баланс", "скок бабок на балике"])
def test_plain_balance_is_not_topup(text):
    assert "topup" not in classify_text(text).entities


def test_shortfall_with_topup_button():
    answer = topup_advice(PROFILE)                      # 212,40 ₽ на счёте, абонплата 313 ₽
    text = answer.template_text.replace("\u00a0", " ")
    assert "212,40 ₽" in text and "313 ₽" in text and "23.12.2026" in text and "100,61 ₽" in text
    assert answer.facts_used["topup"] == Decimal("100.61")
    assert [(b["kind"], b["amount"]) for b in answer.buttons] == [("topup", 100.61)]


def test_enough_money_no_buttons():
    answer = topup_advice(profile(balance=500))
    assert answer.template_text.startswith("Пополнять не нужно") and answer.buttons == []


@pytest.mark.parametrize("balance,amount", [(313, "1"), (312.995, "1"), (-50, "363.01")])
def test_amount_edges(balance, amount):
    """Баланс равен абонплате — пополнить на минимум 1 ₽ (стенд принимает от 1 ₽); минус — абонплата + долг."""
    assert topup_advice(profile(balance=balance)).facts_used["topup"] == Decimal(amount)


def test_over_payment_limit_goes_to_operator():
    answer = topup_advice(profile(left=50))
    assert [b["kind"] for b in answer.buttons] == ["handoff"] and "оператор" in answer.template_text


def test_missing_data_falls_back_to_card():
    p = profile()
    del p["roaming"]["tariff"]["constructor"]["abon"]
    assert topup_advice(p) is None
