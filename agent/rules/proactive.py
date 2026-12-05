"""Проактивная плашка на главной (бонус кейса): агент сам замечает проблему по профилю и предлагает разобраться.

Логика — тот же движок регламента, что и в чате: если причина «не работает интернет» найдена (кроме «всё в норме»),
показываем её; иначе — если денег не хватает на ближайшую абонплату. Проблемы нет — null (плашки нет).
Кнопка плашки открывает чат и отправляет message от имени абонента — дальше обычный ответ агента.
"""
from __future__ import annotations

import re
from typing import Any

from agent.rules.account import topup_advice
from agent.rules.internet import InternetGuidance, diagnose_profile


def first_sentence(text: str) -> str:
    match = re.match(r"(.+?[.!?])(\s|$)", text.strip())
    return match.group(1) if match else text.strip()


def hint(profile: dict) -> dict[str, Any] | None:
    try:
        answer = diagnose_profile(profile)
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        answer = None
    if answer is not None and not (isinstance(answer, InternetGuidance) and answer.topic == "apn"):
        return {"title": "Похоже, мобильный интернет работает с ограничениями",
                "text": first_sentence(answer.template_text),
                "message": "Не работает интернет", "button": "Разобраться"}
    advice = topup_advice(profile)
    if advice is not None and advice.facts_used.get("topup"):
        return {"title": "Не хватает денег на абонплату",
                "text": first_sentence(advice.template_text),
                "message": "Сколько нужно пополнить, чтобы хватило?", "button": "Узнать сумму"}
    return None
