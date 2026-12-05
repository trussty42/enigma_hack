"""Проверка ответа модели: что пропускаем и что отклоняем."""
from decimal import Decimal

import pytest

from agent.validate import validate, values

TEMPLATE = "Абонплата не списана. Пополните баланс минимум на 100,61 ₽, затем включите и выключите авиарежим."
FACTS = {"topup": Decimal("100.61")}


def test_good_rephrase_passes():
    text = "Абонплата пока не списалась. Пополните счёт хотя бы на 100,61 ₽, а потом включите и выключите авиарежим."
    assert validate(text, TEMPLATE, FACTS).ok


@pytest.mark.parametrize("text,reason", [
    ("Пополните баланс на 100,61 ₽ и получите 5 ГБ в подарок.", "number"),             # придумала число
    ("Абонплата не списана. Пополните баланс и включите авиарежим.", "lost"),          # потеряла сумму
    ("Пополните баланс на 100.6 ₽, затем включите авиарежим.", "number"),              # исказила сумму
    ("Пополните на 100,61 ₽ до 25.12.2026.", "number"),                                 # придумала дату
    ("Please top up 100,61 ₽ and toggle airplane mode on your phone now.", "language"),
    ("请充值 100,61 ₽。", "language"),
    ("Абонплата не списана. Пополните баланс минимум на 100,61 ₽, затем", "unfinished"),
    ("Как языковая модель, советую пополнить на 100,61 ₽.", "leak"),
    ("Пополните на 100,61 ₽ по ссылке https://pay.example.com.", "url"),
    ("", "empty"),
])
def test_bad_answers_are_rejected(text, reason):
    check = validate(text, TEMPLATE, FACTS)
    assert not check.ok and check.reason.startswith(reason), check.reason


def test_truncated_by_model_is_rejected():
    assert validate("Пополните на 100,61 ₽.", TEMPLATE, FACTS, finish_reason="length").reason == "truncated"


def test_repeats_are_rejected():
    text = ("Пополните баланс минимум на 100,61 ₽, затем включите авиарежим. "
            "Пополните баланс минимум на 100,61 ₽, затем включите авиарежим.")
    assert validate(text, TEMPLATE, FACTS).reason == "repeat"


def test_dates_and_number_formats():
    assert values("Следующее списание 20.12.2026") == {("date", "2026-12-20")}
    assert values("212,40 ₽") == values("212.4")
    tpl = "Пакет интернета исчерпан. Скорость снижена до следующего списания абонплаты (20.12.2026)."
    assert validate("Пакет интернета закончился, скорость снижена до 20.12.2026, когда спишется абонплата.", tpl).ok
