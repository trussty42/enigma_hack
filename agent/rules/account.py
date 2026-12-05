"""Карточка счёта по данным GET /profile."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from agent.contracts import Answer, Intent, Route
from agent.events import rub


def total(items, key):
    """Отсутствующее или повреждённое слагаемое делает сумму неизвестной."""
    if not isinstance(items, list) or not items:
        return None
    try:
        values = [Decimal(str(item[key])) for item in items]
        if all(value.is_finite() for value in values):
            return sum(values)
    except (TypeError, KeyError, InvalidOperation):
        pass
    return None


def next_charge(plan, roaming):
    for raw, fmt in ((plan.get("nextChargeDate"), "%d.%m.%Y"), (roaming.get("charge_date"), None)):
        if not isinstance(raw, str):
            continue
        try:
            day = datetime.strptime(raw, fmt).date() if fmt else date.fromisoformat(raw[:10])
            return day.strftime("%d.%m.%Y")
        except ValueError:
            continue
    return None


def quantity(value):
    return format(value.normalize(), "f").replace(".", ",")


def info_card(profile: dict, intent: Intent) -> Answer:
    billing = profile.get("billing") or {}
    plan = (billing.get("tariff") or {}).get("tariffPlan") or {}
    roaming = profile.get("roaming") or {}
    fee = (roaming.get("tariff") or {}).get("constructor") or {}
    balance = total(billing.get("balance"), "sum")
    abon = total([fee], "abon")
    fields = {
        "Тариф": plan.get("name"),
        "Баланс": rub(balance) if balance is not None else None,
        "Абонплата": rub(abon) if abon is not None else None,
        "Следующее списание": next_charge(plan, roaming),
    }
    packs = billing.get("resourcePack") or []
    for unit, label, suffix in (("Гб", "Интернет", "ГБ"), ("Мин", "Минуты", "мин"), ("SMS", "Сообщения", "SMS")):
        selected = [p for p in packs if isinstance(p, dict) and str(p.get("unit_name")).casefold() == unit.casefold()]
        left = total(selected, "volume")
        nominal = total(selected, "nominal")
        value = None
        if left is not None:
            value = quantity(left)
            if nominal is not None:
                value += f" из {quantity(nominal)}"
            value += f" {suffix}"
        fields[label] = value

    facts = {label: value for label, value in fields.items() if value is not None}
    rows = [{"label": label, "value": value or "Нет данных"} for label, value in fields.items()]
    return Answer(route=Route.SOLVE, intent=intent, template_text="", facts_used=facts,
                  card={"title": "Ваш тариф и баланс", "rows": rows})
