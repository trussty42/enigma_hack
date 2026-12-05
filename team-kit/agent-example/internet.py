"""Первый сценарий диагностики для кнопки «Не работает интернет»."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING


def message(text, buttons=()):
    return {"type": "message", "text": text, "buttons": list(buttons)}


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
        return message("Абонплата не списана. Для пополнения недостаточно оставшегося лимита.",
                       [{"kind": "handoff", "label": "Обратиться к оператору",
                         "summary": "Абонплата не списана, суммы в пределах лимита недостаточно."}])
    label = f"{amount:.2f}".replace(".", ",") + " ₽"
    return message(f"Абонплата не списана. Пополните баланс минимум на {label}, "
                   "затем включите и выключите авиарежим.",
                   [{"kind": "topup", "label": f"Пополнить на {label}", "amount": float(amount)}])


async def internet_events(token, stand):
    yield {"type": "status", "label": "Проверяю остатки и списание абонплаты…"}
    profile = await stand("GET", "/profile", token)
    try:
        answer = unpaid_fee(profile)
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        answer = None
    yield answer or message("По данным профиля не удалось подтвердить причину. Передать вопрос оператору?",
                            [{"kind": "handoff", "label": "Передать оператору",
                              "summary": "Не работает интернет. Проверен профиль, причина не установлена."}])
