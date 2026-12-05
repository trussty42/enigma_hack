"""Объяснение списаний по операциям текущего абонента."""
from datetime import date
from decimal import Decimal

from agent import events
from agent.contracts import Answer, Intent, Route
from agent.rules.account import total


def explain_charges(profile, question, refund=False):
    detail = profile.get("detalization") or {}
    operations = detail.get("operations")
    categories = {c["id"]: c.get("name") for c in detail.get("categories") or []
                  if isinstance(c, dict) and "id" in c}
    catalog = profile.get("available_services") or []
    services = {s["id"]: s for s in catalog if isinstance(s, dict) and "id" in s}
    amounts = {}
    buttons = {}
    incomplete = not isinstance(operations, list)
    for op in operations if isinstance(operations, list) else []:
        price = total([op], "price")
        if price is None:
            incomplete = True
            continue
        if price <= 0:
            continue
        service = services.get(op.get("service_id"), {})
        kind = str(op.get("type", "")).upper()
        name = (op.get("name") or service.get("name") or categories.get(op.get("category_id"))
                or {"CALL": "Звонки", "SMS": "Сообщения", "FEE": "Плата по счёту"}.get(kind, "Списание"))
        try:
            day = date.fromisoformat(str(op["date"])[:10]).strftime("%d.%m.%Y")
        except (KeyError, ValueError):
            day = "Дата не указана"
        key = f"{day} · {name}"
        amounts[key] = amounts.get(key, Decimal(0)) + price
        if service.get("can_deactivate") is True and service.get("name") and service.get("is_active") is not False:
            sid = service["id"]
            buttons[sid] = events.service_button(f"Отключить «{service['name']}»", sid, "deactivate", catalog)

    if amounts:
        text = "Списания в доступной детализации:\n" + "\n".join(
            f"{label} — {events.rub(amount)}" for label, amount in amounts.items())
        if incomplete:
            text += "\nУ части операций не указана сумма."
    elif incomplete:
        text = "Недостаточно данных, чтобы объяснить списание."
    else:
        text = "В доступных операциях платных списаний нет."

    intent = Intent.DISPUTE_CHARGE
    if refund:
        return Answer(route=Route.HANDOFF, intent=intent, facts_used=amounts,
                      template_text="Передаю запрос на возврат оператору.",
                      handoff={"question": question, "summary": f"Абонент просит возврат. {text}",
                               "checked": ["детализация"] if isinstance(operations, list) else [], "intent": intent.value})
    if incomplete:
        buttons["operator"] = events.handoff_button(text)
    return Answer(route=Route.SOLVE, intent=intent, template_text=text,
                  facts_used=amounts, buttons=list(buttons.values()))
