"""Диагностика для кнопки «Не работает интернет»."""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING

from agent import events
from agent.contracts import Answer, Intent, Route


def number(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Ожидалось конечное число")
    return result


def diagnose_profile(profile):
    """Выдать рекомендацию только если исключены причины выше по регламенту."""
    billing = profile["billing"]
    services = billing["services"]
    if profile["regional_restriction"] is not False:
        return None
    for service in services["service"] + services["ownTariffService"]:
        if int(service["id"]) in (2207, 2208) and service.get("is_blocked") not in (True, 1, "1"):
            return None

    volumes = [number(p["volume"]) for p in billing["resourcePack"]
               if p["unit_name"].casefold() == "гб"]
    if not volumes or any(volume < 0 for volume in volumes):
        return None

    empty_package = not any(volumes)
    if empty_package and str(profile["roaming"].get("status_id")) != "3":
        return exhausted_package(profile)
    if not billing.get("balance"):
        return None
    balance = sum(number(b["sum"]) for b in billing["balance"])
    if not empty_package:
        if balance >= 0:
            return None
        amount = (abs(balance) + Decimal(10)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
        if amount > number(profile["payment_limit"]["left_rub"]):
            return offer_operator("Баланс отрицательный. Для пополнения недостаточно оставшегося лимита.")
        return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN,
                      template_text=f"Баланс отрицательный. Пополните баланс минимум на {events.rub(amount)}.",
                      facts_used={"topup": amount}, buttons=[events.topup_button(amount)])

    fee = number(profile["roaming"]["tariff"]["constructor"]["abon"])
    amount = max(Decimal(1), fee - balance + Decimal("0.01"))
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    if amount > number(profile["payment_limit"]["left_rub"]):
        return offer_operator("Абонплата не списана. Для пополнения недостаточно оставшегося лимита.")
    return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN,
                  template_text=f"Абонплата не списана. Пополните баланс минимум на {events.rub(amount)}, "
                                "затем включите и выключите авиарежим.",
                  facts_used={"topup": amount}, buttons=[events.topup_button(amount)])


def exhausted_package(profile):
    tariff = profile["billing"].get("tariff", {}).get("tariffPlan", {})
    next_date = tariff.get("nextChargeDate")
    if not next_date and profile["roaming"].get("charge_date"):
        next_date = date.fromisoformat(profile["roaming"]["charge_date"][:10]).strftime("%d.%m.%Y")
    text = "Пакет интернета исчерпан. Скорость снижена до следующего списания абонплаты"
    text += f" ({next_date})." if next_date else "."
    facts = {"next_charge_date": next_date} if next_date else {}
    buttons = []
    catalog = profile.get("available_services") or []
    for item in catalog:
        service_id = item.get("id")
        if service_id not in (1249, 1740) or item.get("can_activate") is not True:
            continue
        name = item.get("name")
        if not name or item.get("price_rub") is None:
            continue
        price = number(item["price_rub"])
        label = f"{name} — {events.rub(price)}"
        buttons.append(events.service_button(label, service_id, "activate", catalog))
        facts[f"service_{service_id}"] = {"name": name, "price": price}
    return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN,
                  template_text=text, facts_used=facts, buttons=buttons)


def offer_operator(reason):
    return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN,
                  template_text=f"{reason} Передать вопрос оператору?",
                  buttons=[events.handoff_button(f"Не работает интернет. {reason}")])


def diagnose_internet(profile):
    try:
        answer = diagnose_profile(profile)
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        answer = None
    return answer or offer_operator("По данным профиля не удалось подтвердить причину.")
