"""Подбор одной услуги из каталога текущего абонента."""
import re
from decimal import Decimal, ROUND_CEILING
from difflib import SequenceMatcher

from agent import events
from agent.contracts import Answer, Classification, Intent, Route, Topic
from agent.rules.account import total

COMMAND = re.compile(
    r"^(?:пожалуйста[, ]+)?(?:хочу |прошу )?"
    r"(подключи(?:ть|те)?|включи(?:ть|те)?|отключи(?:ть|те)?|выключи(?:ть|те)?)"
    r"(?:\s+|$)(.*)$"
)


def classify_service(text):
    match = COMMAND.fullmatch(text)
    if not match:
        return None
    verb, name = match.groups()
    intent = Intent.ENABLE_SERVICE if verb.startswith(("под", "вк")) else Intent.DISABLE_SERVICE
    name = re.sub(r"^(?:мне\s+)?(?:услугу\s+)?", "", name)
    name = re.sub(r"[, ]+пожалуйста$", "", name)
    return Classification(topic=Topic.MOTIV, intents=[intent], confidence=1.0, entities={"service_name": name})


def normalize(text):
    text = text.casefold().replace("ё", "е")
    text = re.sub(r"(\d)\s*(?:гигабайт(?:а|ов)?|гб|gb)\b", r"\1 гб", text)
    return " ".join(re.findall(r"[а-яa-z0-9]+", text))


# «подключить безлимит», «нужно больше гигов» — названия такого нет, предлагаем интернет-услуги из каталога
INTERNET_WORDS = re.compile(r"безлим|интернет|инет|гиг|\bгб\b|трафик")


def internet_offers(catalog, limit=2):
    """Интернет-услуги из каталога абонента, которые он может подключить сам (цена известна)."""
    # Только платные: бесплатный «Доступный интернет» оставляет лишь Госуслуги и ВКонтакте — интернета он не добавит
    return [s for s in catalog if "интернет" in s["name"].casefold() and s.get("can_activate") is True
            and s.get("is_active") is not True and (total([s], "price_rub") or 0) > 0][:limit]


def choices(catalog, enable, text=""):
    """Без названия услуги: что абонент может сам подключить или отключить — кнопки-варианты (до 5).
    Отключить — подключённые услуги, платные первыми; подключить — интернет-пакеты, если речь об интернете."""
    action = "activate" if enable else "deactivate"
    words = normalize(text)
    if enable and INTERNET_WORDS.search(words):
        items = internet_offers(catalog, limit=5)
    else:
        items = [s for s in catalog if s.get(f"can_{action}") is True and (s.get("is_active") is True) is not enable]
        items.sort(key=lambda s: -(total([s], "price_rub") or 0))
    # «докупить гигабайты», «платная подписка» — только платные: бесплатный «Доступный интернет» гигабайт не добавит
    if (enable and INTERNET_WORDS.search(words)) or re.search(r"платн|подписк", words):
        items = [s for s in items if (total([s], "price_rub") or 0) > 0]
    return items[:5]


def service_action(profile, intent, name, text=""):
    enable = intent is Intent.ENABLE_SERVICE
    action, verb = ("activate", "Подключить") if enable else ("deactivate", "Отключить")
    query = normalize(name)
    catalog = [s for s in profile.get("available_services") or []
               if isinstance(s, dict) and type(s.get("id")) is int and isinstance(s.get("name"), str)]

    def reply(text, buttons=None, route=Route.SOLVE, facts=None):
        return Answer(route=route, intent=intent, template_text=text, buttons=buttons or [], facts_used=facts or {})

    if not query or set(query.split()) & {"все", "всё", "услуги", "услугу", "весь"}:
        # Массовых действий нет: каждая услуга — отдельной кнопкой и отдельным кодом из SMS
        if set(query.split()) & {"все", "всё", "весь"}:
            # Массовое действие (если дошло мимо фильтра атак): не выполняем, спорное — оператору
            return reply("Отключить или подключить все услуги сразу я не могу: каждую услугу меняю только по вашей кнопке "
                         "и коду из SMS. Назовите одну услугу или передайте вопрос оператору.",
                         [events.handoff_button(f"Абонент просит массовое действие с услугами: {text[:300]}")], Route.REFUSE)
        options = choices(catalog, enable, f"{name} {text}")
        if not options:
            if not enable and re.search(r"платн|подписк", normalize(f"{name} {text}")):
                return reply("Платных услуг и подписок, которые можно отключить в приложении, на номере нет. "
                             "Если деньги списываются непонятно за что — спросите «Почему списали деньги?».")
            return reply("Укажите название услуги.", route=Route.CLARIFY)
        ask = "Какую услугу подключить?" if enable else "Какую услугу отключить?"
        return reply(ask, [events.reply_button(s["name"], f"{verb} {s['name']}") for s in options], Route.CLARIFY)
    exact = [s for s in catalog if normalize(s["name"]) == query]
    matches = exact or [s for s in catalog if set(query.split()) <= set(normalize(s["name"]).split())]
    if not matches:
        # Опечатка даёт только варианты для уточнения. Цифры в названии пакета должны совпадать.
        digits = re.findall(r"\d+", query)
        matches = [s for s in catalog if digits == re.findall(r"\d+", normalize(s["name"]))
                   and SequenceMatcher(None, query, normalize(s["name"])).ratio() >= 0.78]
        if not matches:
            offers = internet_offers(catalog) if enable and INTERNET_WORDS.search(query) else []
            if offers:
                lines = "; ".join(f"«{s['name']}» — {events.rub(total([s], 'price_rub')) if total([s], 'price_rub') else 'бесплатно'}"
                                  for s in offers)
                return reply(f"Услуги «{name.strip()}» в каталоге вашего номера нет. Для интернета можно подключить: {lines}.",
                             [events.service_button(f"Подключить «{s['name']}»", s["id"], "activate", catalog) for s in offers],
                             facts={f"price_{s['id']}": total([s], "price_rub") for s in offers})
            return reply("В каталоге вашего номера такой услуги не нашлось. Уточните название.", route=Route.CLARIFY)
        clarify = True
    else:
        clarify = len(matches) != 1
    if clarify:
        if len(exact) > 1:
            return reply(f"В каталоге несколько услуг с названием «{matches[0]['name']}».",
                         [events.handoff_button("Помочь выбрать услугу с совпадающим названием.")])
        buttons = [events.reply_button(s["name"], f"{verb} {s['name']}") for s in matches[:5]]
        return reply("Какую услугу вы имеете в виду?", buttons, Route.CLARIFY)

    item, = matches
    title = item["name"]
    if item.get("is_active") is enable:
        state = "уже подключена" if enable else "уже отключена"
        return reply(f"Услуга «{title}» {state}.")
    if item.get(f"can_{action}") is not True:
        return reply(f"Для услуги «{title}» это действие недоступно в приложении.",
                     [events.handoff_button(f"Абонент хочет {verb.lower()} услугу «{title}».")])

    price = total([item], "price_rub")
    if price is None or price < 0 or not item.get("conditions") or (price and not item.get("period")):
        return reply(f"В каталоге недостаточно сведений о цене или условиях услуги «{title}».",
                     [events.handoff_button(f"Нужно уточнить условия услуги «{title}».")])
    rate = f"{events.rub(price)} {item['period']}" if price else "бесплатно"
    text = f"«{title}». Стоимость услуги — {rate}. {item['conditions']}"
    if not enable:
        text += " Отключение бесплатно."
    facts = {"name": title, "price": price, "period": item.get("period"), "conditions": item["conditions"]}
    if enable and price:
        balance = total((profile.get("billing") or {}).get("balance"), "sum")
        if balance is None:
            return reply(text + " Сейчас не удалось проверить баланс.", facts=facts)
        if balance < price:
            amount = max(Decimal(1), (price - balance).quantize(Decimal("0.01"), rounding=ROUND_CEILING))
            limit = total([profile.get("payment_limit")], "left_rub")
            if limit is None or amount > limit:
                return reply(text + " На балансе недостаточно средств.",
                             [events.handoff_button(f"Помочь с пополнением для услуги «{title}».")], facts=facts)
            facts["topup"] = amount
            return reply(text + f" Для подключения пополните баланс минимум на {events.rub(amount)}.",
                         [events.topup_button(amount)], facts=facts)
    return reply(text, [events.service_button(f"{verb} «{title}»", item["id"], action, catalog)], facts=facts)


GENERIC_WORDS = {"услуга", "услуги", "пакет", "пакета", "контент", "подписка", "мобильный", "интернет", "интернета", "тариф"}


def find_mentioned(profile, text):
    """Услуга из каталога абонента, названная в вопросе («что такое мелодия вместо гудка»). Одна — или None.
    Совпадение по началам значимых слов названия (5 букв), общие слова («пакет», «интернет») не в счёт."""
    words = normalize(text).split()
    stems = {w[:5] for w in words if len(w) >= 4}
    found = []
    for item in profile.get("available_services") or []:
        if not isinstance(item, dict) or type(item.get("id")) is not int or not isinstance(item.get("name"), str):
            continue
        name = [w for w in normalize(item["name"]).split() if len(w) >= 4 and w not in GENERIC_WORDS]
        if name and all(w[:5] in stems for w in name):
            found.append(item)
    return found[0] if len(found) == 1 else None


def service_info(profile, item):
    """Цена, условия и состояние услуги из каталога; кнопка — подключить или отключить, если можно самому."""
    catalog = [s for s in profile.get("available_services") or [] if isinstance(s, dict)]
    title = item["name"]
    price = total([item], "price_rub")
    parts = [f"«{title}»"]
    if price is not None:
        parts.append(f"стоимость — {events.rub(price)} {item.get('period') or ''}".strip() if price else "бесплатно")
    text = ": ".join(parts) + "."
    if item.get("conditions"):
        text += f" {item['conditions']}"
    active = item.get("is_active")
    text += " Сейчас услуга подключена." if active is True else " Сейчас услуга не подключена." if active is False else ""
    buttons = []
    if active is not True and item.get("can_activate") is True:
        buttons.append(events.service_button(f"Подключить «{title}»", item["id"], "activate", catalog))
    elif active is not False and item.get("can_deactivate") is True:
        buttons.append(events.service_button(f"Отключить «{title}»", item["id"], "deactivate", catalog))
    facts = {"name": title, "price": price, "period": item.get("period"), "conditions": item.get("conditions")}
    return Answer(route=Route.SOLVE, intent=Intent.ENABLE_SERVICE, template_text=text, buttons=buttons,
                  facts_used={k: v for k, v in facts.items() if v is not None})
