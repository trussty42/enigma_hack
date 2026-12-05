"""События протокола «приложение ↔ агент» и кнопки. Кнопки собирает только код.

Формат — docs/BRIEFING.md, раздел 10 «Протокол». Кнопка услуги и пополнения запускает подтверждение
в приложении: агент сам услуги не меняет и не платит.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

SERVICE_ACTIONS = {"activate", "deactivate"}


# --- события ---------------------------------------------------------------

def status(label: str) -> dict[str, Any]:
    return {"type": "status", "label": label}


def message(text: str, buttons: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {"type": "message", "text": text}
    if buttons:
        ev["buttons"] = buttons
    return ev


def card(title: str, rows: list[dict[str, str]], buttons: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {"type": "card", "title": title, "rows": rows}
    if buttons:
        ev["buttons"] = buttons
    return ev


def handoff(summary: str, question: str | None = None, checked: list[str] | None = None,
            intent: str | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {"type": "handoff", "summary": summary[:4000]}
    if question:
        ev["question"] = question[:2000]
    if checked:
        ev["checked"] = checked
    if intent:
        ev["intent"] = intent
    return ev


def error(text: str) -> dict[str, Any]:
    return {"type": "error", "text": text}


# --- кнопки ----------------------------------------------------------------

def reply_button(label: str, text: str | None = None) -> dict[str, Any]:
    return {"kind": "reply", "label": label, "text": text or label}


def link_button(label: str, url: str) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise ValueError("ссылка в кнопке должна быть https")
    return {"kind": "link", "label": label, "url": url}


def topup_button(amount: Decimal, label: str | None = None) -> dict[str, Any]:
    """Пополнение на сумму, рассчитанную КОДОМ. Платит человек на странице оплаты."""
    if not isinstance(amount, Decimal):
        raise TypeError("сумма пополнения — только Decimal, посчитанный кодом")
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount < 1:
        raise ValueError("стенд принимает пополнение от 1 ₽")
    return {"kind": "topup", "label": label or f"Пополнить на {rub(amount)}", "amount": float(amount)}


def service_button(label: str, service_id: int, action: str,
                   available_services: list[dict[str, Any]]) -> dict[str, Any]:
    """Кнопка подключения/отключения. Только услуги из каталога абонента, которыми он управляет сам."""
    if action not in SERVICE_ACTIONS:
        raise ValueError(f"недопустимое действие: {action}")
    item = next((s for s in available_services if s.get("id") == service_id), None)
    if item is None:
        raise ValueError(f"услуги {service_id} нет в available_services абонента")
    allowed = item.get("can_activate") if action == "activate" else item.get("can_deactivate")
    if not allowed:
        raise ValueError(f"услугу {service_id} нельзя {action} самостоятельно")
    return {"kind": "service", "label": label, "service_id": service_id, "action": action}


def handoff_button(summary: str, label: str = "Позвать оператора") -> dict[str, Any]:
    return {"kind": "handoff", "label": label, "summary": summary[:4000]}


# --- формат ----------------------------------------------------------------

def rub(x: Decimal) -> str:
    """193.01 → «193,01 ₽», 313 → «313 ₽». Единый формат сумм для текста и кнопок."""
    q = x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    s = f"{q:,.2f}".replace(",", " ").replace(".", ",")
    if s.endswith(",00"):
        s = s[:-3]
    return f"{s} ₽"
