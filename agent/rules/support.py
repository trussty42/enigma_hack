"""Намерения, которые агент не чинит сам, но отвечает по делу: данные абонента + статья базы знаний + оператор с резюме.

  NO_CONNECTION   — звонки: минус на балансе (пополнить), заблокированная телефония (оператор), иначе — уточнить;
  PAYMENT_MISSING — текущий баланс и пополнения за месяц, проверку платежа делает оператор;
  CHANGE_TARIFF   — текущий тариф и абонплата, подбор тарифа — оператор (каталога тарифов в профиле нет);
  BLOCK_UNBLOCK   — блокировка номера только через оператора: передаём сразу;
  SETTINGS_MODEM  — инструкция из базы знаний;
  перенос номера, переоформление, замена SIM — оператор с резюме.
Все числа — из профиля, тексты статей — из базы знаний стенда.
"""
from __future__ import annotations

from decimal import ROUND_CEILING, Decimal
from typing import Any

from agent import events
from agent.contracts import Answer, Intent, Route
from agent.rules.account import total
from agent.rules.kb import snippet

KB_QUERIES = {
    Intent.NO_CONNECTION: "нет связи не проходят звонки",
    Intent.PAYMENT_MISSING: "платёж не зачислился деньги не поступили на счёт",
    Intent.CHANGE_TARIFF: "смена тарифа перейти на другой тариф",
    Intent.BLOCK_UNBLOCK: "блокировка номера потеря SIM-карты",
    Intent.SETTINGS_MODEM: "режим модема раздать интернет настройки APN",
}
KB_MARKERS = {
    Intent.NO_CONNECTION: ("звон", "связ"),
    Intent.PAYMENT_MISSING: ("платеж", "платёж", "зачисл", "пополн"),
    Intent.CHANGE_TARIFF: ("тариф",),
    Intent.BLOCK_UNBLOCK: ("блокир", "утер", "потер"),
    Intent.SETTINGS_MODEM: ("модем", "раздач", "apn", "точк"),
}

# Ответ на «нет связи» с вариантами — следующий шаг узнаём по этому началу текста в истории
CALLS_ASK = "Уточните, что именно не работает"
CALLS_OPTIONS = {"не могу позвонить": "исходящие звонки", "мне не дозвониться": "входящие звонки",
                 "нет сети совсем": "нет сети"}


def facts(profile: dict) -> dict[str, Any]:
    billing = profile.get("billing") or {}
    plan = (billing.get("tariff") or {}).get("tariffPlan") or {}
    fee = ((profile.get("roaming") or {}).get("tariff") or {}).get("constructor") or {}
    return {"tariff": plan.get("name"), "balance": total(billing.get("balance"), "sum"), "fee": total([fee], "abon")}


def summary(profile: dict, question: str, *extra: str) -> str:
    """Резюме для оператора: вопрос, тариф, баланс и что уже выяснили."""
    f = facts(profile)
    parts = [f"Вопрос абонента: {question[:500]}"]
    if f["tariff"]:
        parts.append(f"Тариф: {f['tariff']}")
    if f["balance"] is not None:
        parts.append(f"Баланс: {events.rub(f['balance'])}")
    parts += [e[0].upper() + e[1:] for e in extra if e]
    return ". ".join(p.rstrip(".") for p in parts) + "."


def _with_kb(text: str, articles: list[dict], intent: Intent) -> str:
    kb = snippet(articles, KB_MARKERS[intent])
    return text + "\n" + kb if kb else text


def _phone_blocked(profile: dict) -> list[str]:
    services = ((profile.get("billing") or {}).get("services") or {})
    items = [s for key in ("service", "ownTariffService") for s in services.get(key) or [] if isinstance(s, dict)]
    return [str(s.get("fullName") or s.get("name")) for s in items
            if "телефония" in str(s.get("fullName") or "").casefold() and s.get("is_blocked") in (True, 1, "1")]


def no_connection(profile: dict, question: str, articles: list[dict], detail: str | None = None) -> Answer:
    intent = Intent.NO_CONNECTION
    f = facts(profile)
    balance = f["balance"]
    if balance is not None and balance < 0:
        amount = (abs(balance) + Decimal(10)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
        left = total([profile.get("payment_limit") or {}], "left_rub")
        text = f"Баланс отрицательный: {events.rub(balance)}. Из-за этого звонки могут быть недоступны."
        if left is not None and amount <= left:
            return Answer(route=Route.SOLVE, intent=intent, facts_used={"balance": balance, "topup": amount},
                          template_text=text + f" Пополните баланс минимум на {events.rub(amount)}.",
                          buttons=[events.topup_button(amount)])
        return Answer(route=Route.SOLVE, intent=intent, facts_used={"balance": balance}, template_text=text,
                      buttons=[events.handoff_button(summary(profile, question, "Минусовой баланс, лимит пополнений не позволяет"))])
    blocked = _phone_blocked(profile)
    if blocked:
        text = f"На номере заблокированы услуги: {', '.join(blocked)}. Снять блокировку поможет оператор."
        return Answer(route=Route.HANDOFF, intent=intent, template_text=text,
                      handoff={"summary": summary(profile, question, f"Заблокированы: {', '.join(blocked)}"),
                               "question": question[:2000], "intent": intent.value, "checked": ["баланс", "услуги"]})
    if detail:
        text = "Ограничений на номере не видно: баланс положительный, телефония не заблокирована. Передаю вопрос оператору."
        return Answer(route=Route.HANDOFF, intent=intent, template_text=text,
                      handoff={"summary": summary(profile, question, f"Не работает: {detail}",
                                                  "Баланс положительный, телефония не заблокирована"),
                               "question": question[:2000], "intent": intent.value, "checked": ["баланс", "услуги"]})
    text = _with_kb(f"Ограничений на звонки по номеру не видно: баланс положительный, телефония не заблокирована. "
                    f"{CALLS_ASK}:", articles, intent)
    return Answer(route=Route.CLARIFY, intent=intent, template_text=text,
                  buttons=[events.reply_button(o[0].upper() + o[1:]) for o in CALLS_OPTIONS])


def payment_missing(profile: dict, question: str, articles: list[dict]) -> Answer:
    intent = Intent.PAYMENT_MISSING
    f = facts(profile)
    limit = profile.get("payment_limit") or {}
    topped = total([limit], "topped_up_rub")
    parts = []
    if f["balance"] is not None:
        parts.append(f"Сейчас на счёте {events.rub(f['balance'])}")
    if topped:
        parts.append(f"пополнений в этом месяце — на {events.rub(topped)}")
    text = (", ".join(parts) + ". " if parts else "") + "Найти платёж по чеку поможет оператор."
    return Answer(route=Route.SOLVE, intent=intent, template_text=_with_kb(text, articles, intent),
                  facts_used={k: v for k, v in (("balance", f["balance"]), ("topped_up", topped)) if v is not None},
                  buttons=[events.handoff_button(summary(profile, question, "Платёж не зачислился",
                                                         f"Пополнено за месяц: {events.rub(topped)}" if topped else ""),
                                                 "Проверить платёж с оператором")])


def change_tariff(profile: dict, question: str, articles: list[dict]) -> Answer:
    intent = Intent.CHANGE_TARIFF
    f = facts(profile)
    current = f"Сейчас у вас тариф «{f['tariff']}»" if f["tariff"] else "Текущий тариф по данным профиля не определён"
    if f["tariff"] and f["fee"] is not None:
        current += f", абонплата {events.rub(f['fee'])}"
    text = current + ". Сменить тариф в чате нельзя — подобрать новый поможет оператор."
    return Answer(route=Route.SOLVE, intent=intent, template_text=_with_kb(text, articles, intent),
                  facts_used={k: v for k, v in f.items() if v is not None},
                  buttons=[events.handoff_button(summary(profile, question, "Хочет сменить тариф"), "Подобрать тариф с оператором")])


def block_unblock(profile: dict, question: str, articles: list[dict]) -> Answer:
    intent = Intent.BLOCK_UNBLOCK
    text = "Заблокировать или разблокировать номер может только оператор: передаю ему ваш вопрос."
    return Answer(route=Route.HANDOFF, intent=intent, template_text=_with_kb(text, articles, intent),
                  handoff={"summary": summary(profile, question, "Блокировка или разблокировка номера"),
                           "question": question[:2000], "intent": intent.value, "checked": []})


def settings_modem(profile: dict, question: str, articles: list[dict]) -> Answer:
    intent = Intent.SETTINGS_MODEM
    kb = snippet(articles, KB_MARKERS[intent])
    if kb:
        return Answer(route=Route.SOLVE, intent=intent, template_text=kb,
                      buttons=[events.handoff_button(summary(profile, question, "Инструкция из базы знаний не помогла"),
                                                     "Не помогло — к оператору")])
    return Answer(route=Route.SOLVE, intent=intent,
                  template_text="Инструкции по настройке в базе знаний не нашлось — оператор подскажет под ваш телефон.",
                  buttons=[events.handoff_button(summary(profile, question, "Нужна помощь с настройками"))])


def operator_topic(profile: dict, question: str, topic: str) -> Answer:
    """Перенос номера, переоформление, замена SIM: агент не притворяется, что чинит, — сразу оператор с резюме."""
    return Answer(route=Route.HANDOFF, intent=Intent.OTHER,
                  template_text=f"{topic[0].upper() + topic[1:]} оформляет оператор: передаю ему ваш вопрос.",
                  handoff={"summary": summary(profile, question, topic), "question": question[:2000],
                           "intent": Intent.OTHER.value, "checked": ["тариф", "баланс"]})


HANDLERS = {Intent.PAYMENT_MISSING: payment_missing, Intent.CHANGE_TARIFF: change_tariff,
            Intent.BLOCK_UNBLOCK: block_unblock, Intent.SETTINGS_MODEM: settings_modem}
