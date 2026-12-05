from decimal import Decimal

import pytest

from agent import events as ev

CATALOG = [
    {"id": 1740, "name": "3 ГБ", "can_activate": True, "can_deactivate": False},
    {"id": 2027, "name": "Доступный интернет", "can_activate": False, "can_deactivate": True},
]


def test_service_button_only_from_catalog():
    assert ev.service_button("Подключить 3 ГБ", 1740, "activate", CATALOG)["service_id"] == 1740
    with pytest.raises(ValueError):
        ev.service_button("x", 9999, "activate", CATALOG)       # нет в каталоге
    with pytest.raises(ValueError):
        ev.service_button("x", 1740, "deactivate", CATALOG)     # нельзя отключить самому
    with pytest.raises(ValueError):
        ev.service_button("x", 2027, "delete_all", CATALOG)     # неизвестное действие


def test_topup_requires_decimal_and_formats_label():
    b = ev.topup_button(Decimal("193.01"))
    assert b["amount"] == 193.01 and b["label"] == "Пополнить на 193,01 ₽"
    with pytest.raises(TypeError):
        ev.topup_button(193.01)


def test_rub_format():
    assert ev.rub(Decimal("313")) == "313 ₽"
    assert ev.rub(Decimal("1234.5")) == "1 234,50 ₽"
