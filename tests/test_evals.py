"""Эвалы запускаются и считают метрики; проверка чисел ловит число, которого нет в данных."""
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
import run_all  # noqa: E402


def test_runner_produces_report():
    assert run_all.main(["-k", "internet-3"]) == 0


def test_number_check_ignores_dates_and_flags_invented_numbers():
    profile = {"balance": 212.4, "date": "2026-11-12T08:57:48"}
    evs = [{"type": "message", "text": "12.11.2026 списано, баланс 212,40 ₽, а ещё 999 ₽",
            "buttons": [{"kind": "topup", "amount": 100.61, "label": "Пополнить на 100,61 ₽"}]}]
    total, ok, bad = run_all.grounded_numbers(evs, profile)
    assert bad == ["999"] and total == 3 and ok == 2
    assert Decimal("212.4") in run_all.numbers("212,40")
