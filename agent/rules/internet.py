"""Первый сценарий диагностики для кнопки «Не работает интернет»."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING


from agent import events
from agent.contracts import Answer, Intent, Route


def number(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Ожидалось конечное число")
    return result


def unpaid_fee(profile):
    """Выдать рекомендацию только если исключены причины выше по регламенту."""
    billing = profile["billing"]
    services = billing["services"]
    if profile["regional_restriction"] is not False:
        return None
    for service in services["service"] + services["ownTariffService"]:
        if int(service["id"]) in (2207, 2208) and service.get("is_blocked") not in (True, 1, "1"):
            return None

    roaming = profile["roaming"]
    volumes = [number(p["volume"]) for p in billing["resourcePack"]
               if p["unit_name"].casefold() == "гб"]
    if str(roaming.get("status_id")) != "3" or not volumes or any(volumes):
        return None

    if not billing["balance"]:
        return None
    balance = sum(number(b["sum"]) for b in billing["balance"])
    fee = number(roaming["tariff"]["constructor"]["abon"])
    amount = max(Decimal(1), fee - balance + Decimal("0.01"))
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    if amount > number(profile["payment_limit"]["left_rub"]):
        return offer_operator("Абонплата не списана. Для пополнения недостаточно оставшегося лимита.")
    return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN,
                  template_text=f"Абонплата не списана. Пополните баланс минимум на {events.rub(amount)}, "
                                "затем включите и выключите авиарежим.",
                  facts_used={"topup": amount}, buttons=[events.topup_button(amount)])


def offer_operator(reason):
    return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN,
                  template_text=f"{reason} Передать вопрос оператору?",
                  buttons=[events.handoff_button(f"Не работает интернет. {reason}")])


def diagnose_internet(profile):
    try:
        answer = unpaid_fee(profile)
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        answer = None
    return answer or offer_operator("По данным профиля не удалось подтвердить причину.")
