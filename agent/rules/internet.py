"""Диагностика для кнопки «Не работает интернет»."""
from dataclasses import dataclass
from datetime import date
import re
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
    restriction = profile.get("regional_restriction", False)
    if restriction is True:
        return guidance("regional", "В регионе действуют ограничения мобильного интернета. "
                        "Доступны только сервисы из белого списка. Срок снятия ограничений неизвестен.")
    if restriction is not False:
        return None
    billing = profile["billing"]
    services = billing["services"]
    active = set()
    for service in services["service"] + services["ownTariffService"]:
        blocked = service.get("is_blocked", False)
        if blocked in (False, 0, "0"):
            active.add(int(service["id"]))
        elif blocked not in (True, 1, "1"):
            return None
    if active.intersection({2207, 2208}):
        answer = guidance("cooling", "Для SIM действует период охлаждения: мобильный интернет ограничен, "
                          "пока не пройдена проверка (капча).")
        url = captcha_url(profile)
        if url:
            answer.template_text += " " + COOLING_LINK_TIP
            answer.buttons = [events.link_button("Пройти проверку", url)]
        return answer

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
            if 1244 not in active:
                return service_offer(profile, 1244, "activate", "Услуга «Мобильный интернет» отключена.",
                                     "Подключить мобильный интернет")
            if 2027 in active:
                return service_offer(profile, 2027, "deactivate", "Включён «Доступный интернет». "
                                     "Работают только Госуслуги и ВКонтакте.", "Отключить доступный интернет")
            answer = guidance("apn", APN_ADVICE)
            answer.facts_used = {"balance": balance, "gb_left": sum(volumes)}
            return answer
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


def service_offer(profile, service_id, action, diagnosis, label):
    catalog = profile.get("available_services") or []
    if not any(item.get("id") == service_id and item.get(f"can_{action}") is True for item in catalog):
        return offer_operator(diagnosis + " Самостоятельное изменение услуги сейчас недоступно.")
    return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN, template_text=diagnosis,
                  buttons=[events.service_button(label, service_id, action, catalog)])


APN_ADVICE = "По данным профиля ограничений не видно. Проверьте точку доступа (APN) в настройках мобильной сети."
KB_QUERIES = {"regional": "белые списки перечень доступных сервисов",
              "cooling": "период охлаждения SIM пройти проверку капча",
              "apn": "настройки точки доступа APN мобильный интернет"}


# Совет из базы знаний: проверка проходит только через мобильную сеть
COOLING_LINK_TIP = "Пройдите её по ссылке через мобильную сеть: Wi-Fi и VPN на это время выключите."
# Ссылки нет ни в профиле, ни в базе: SMS не обещаем (на стенде её не будет), честно зовём оператора
COOLING_NO_LINK = "Нажмите «Пройти проверку» — подскажу, как это сделать, или позовите оператора."
# Кнопка «Пройти проверку», когда ссылки на капчу нет ни в профиле, ни в базе: абонент получает инструкцию
COOLING_HOW_Q = "Как пройти проверку (капчу)?"
# База знаний стенда: «воспользоваться капчей из SMS»; проверка проходит только через мобильную сеть
COOLING_HOW = ("Ссылку на проверку (капчу) Мотив присылает в SMS на ваш номер. Откройте её через мобильную сеть: "
               "Wi-Fi и VPN на это время выключите. Если SMS со ссылкой нет — оператор поможет пройти проверку.")
COOLING_HANDOFF = ("Не работает интернет: у SIM период охлаждения (услуга 2207/2208). Ссылки на проверку (капчу) "
                   "в профиле нет — нужна помощь с прохождением проверки.")


def cooling_help():
    """Ответ на кнопку «Пройти проверку» без ссылки: как пройти капчу, и оператор, если SMS нет."""
    return Answer(route=Route.SOLVE, intent=Intent.INTERNET_DOWN, template_text=COOLING_HOW,
                  buttons=[events.handoff_button(COOLING_HANDOFF, "SMS нет — к оператору")])
CAPTCHA_KEYS = ("captcha", "капч", "verif", "check", "провер", "cooling", "охлажд")


def captcha_url(profile, path=""):
    """Ссылка на проверку из профиля, если стенд её отдаёт: https-строка под ключом про капчу/проверку."""
    if isinstance(profile, dict):
        for key, value in profile.items():
            found = captcha_url(value, f"{path}/{key}".casefold())
            if found:
                return found
    elif isinstance(profile, list):
        for value in profile:
            found = captcha_url(value, path)
            if found:
                return found
    elif isinstance(profile, str) and profile.startswith("https://") and any(k in path for k in CAPTCHA_KEYS):
        return profile.strip()
    return None


@dataclass
class InternetGuidance(Answer):
    topic: str = ""


def guidance(topic, text):
    return InternetGuidance(route=Route.SOLVE, intent=Intent.INTERNET_DOWN, template_text=text, topic=topic)


def add_guidance(answer, articles):
    """Ищем инструкцию или целевую ссылку в тематическом фрагменте самой базы."""
    if answer.topic == "cooling" and any(b.get("kind") == "link" for b in answer.buttons or []):
        return   # ссылка на проверку уже взята из профиля
    markers = {"regional": ("белый список", "белые списки", "доступных сервис"),
               "cooling": ("охлажден", "капч"), "apn": ("apn", "точк")}
    for article in articles:
        content = str(article.get("text") or "").strip()
        section = " ".join(str(article.get(k) or "") for k in ("title", "section", "text")).casefold()
        if not any(marker in section for marker in markers[answer.topic]):
            continue
        if answer.topic == "apn":
            if content and "apn" in section:
                answer.template_text += "\n" + content
                break
        else:
            for line in content.splitlines():
                cues = ("список", "сервис", "перечень") if answer.topic == "regional" else ("проверк", "капч")
                if not any(cue in line.casefold() for cue in cues):
                    continue
                # dict.fromkeys: одна и та же ссылка может стоять в строке дважды («url (url)»)
                urls = list(dict.fromkeys(u.rstrip(".,;") for u in re.findall(r"""https://[^\s<>()\[\]"']+""", line)))
                if len(urls) == 1:
                    label = "Список доступных сервисов" if answer.topic == "regional" else "Пройти проверку"
                    answer.buttons = [events.link_button(label, urls[0])]
                    if answer.topic == "cooling":
                        answer.template_text += " " + COOLING_LINK_TIP
                    return
    if answer.topic == "apn":
        answer.buttons = [events.reply_button("Не помогло")]
    elif answer.topic == "cooling":
        answer.template_text += " " + COOLING_NO_LINK
        # Кнопка «Пройти проверку» есть всегда (регламент, причина 2); без ссылки — инструкция и оператор
        answer.buttons = [events.reply_button("Пройти проверку", COOLING_HOW_Q), events.handoff_button(COOLING_HANDOFF)]
    else:
        answer.template_text += " Сейчас нет подтверждённой ссылки."
        answer.buttons = [events.handoff_button(answer.template_text)]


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


def confirmed_diagnosis(profile):
    try:
        return diagnose_profile(profile)
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        return None


def diagnose_internet(profile):
    return confirmed_diagnosis(profile) or offer_operator("По данным профиля не удалось подтвердить причину.")
