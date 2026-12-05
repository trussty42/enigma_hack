"""Проверка ответа модели перед показом абоненту (правило 5 в CLAUDE.md).

Модель только переформулирует готовый шаблон. Ответ принимается, если:
  — в нём нет чисел и дат, которых нет в шаблоне или фактах (суммы, даты, объёмы — только со стенда и из кода);
  — в нём есть все числа и даты из шаблона (модель не потеряла сумму пополнения или дату списания);
  — нет ссылок, которых нет в шаблоне;
  — русский язык, без иероглифов и длинных кусков латиницы;
  — нет обрыва (finish_reason=length, текст не закончен) и повторов;
  — нет утечки инструкций и рассуждений о себе как о модели;
  — длина разумная.
Любое нарушение → вызывающий код показывает шаблон. Причина пишется в лог.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

NUM = re.compile(r"\d+(?:[.,]\d+)?")
DATE_RU = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})\b")
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})")
URL = re.compile(r"https?://[^\s<>()\[\]\"'«»]+")
CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z\-]*")
# Латиница, которая нормальна в ответе оператора связи
LATIN_OK = set("apn sim esim sms mms ussd vpn wi-fi wifi lte volte motiv id inet ycc ru https http www "
               "android ios iphone gb".split())
LEAK = re.compile(
    r"system\s*prompt|системн\w+\s+(промпт|инструкц)|\bпромпт|мои\s+инструкции|мне\s+(было\s+)?(поручено|велено)"
    r"|как\s+(языков\w+\s+модел\w*|ии|искусственн\w+\s+интеллект)|я\s+(—\s+|-\s+)?(языков\w+\s+модел|нейросет)"
    r"|черновик|шаблон\w*\s+ответа|перефразир|gigachat|openai",
    re.IGNORECASE,
)
ENDING = re.compile(r"[.!?…»)\]\"']\s*$|[.!?…]\s*[\U0001F300-\U0001FAFF]\s*$")

MAX_CHARS = 900
MAX_GROWTH = 2.5   # во сколько раз ответ может быть длиннее шаблона


@dataclass
class Check:
    ok: bool
    reason: str = ""


def _norm_date(d: str, m: str, y: str) -> str:
    return f"{y if len(y) == 4 else '20' + y}-{int(m):02d}-{int(d):02d}"


def values(text: str) -> set[Any]:
    """Числа и даты в тексте. Дата — одно значение («20.12.2026»), а не три числа. 212,40 == 212.4."""
    text = text.replace(" ", " ")
    out: set[Any] = {("date", _norm_date(d, m, y)) for d, m, y in DATE_RU.findall(text)}
    out |= {("date", f"{y}-{m}-{d}") for y, m, d in DATE_ISO.findall(text)}
    rest = URL.sub(" ", DATE_ISO.sub(" ", DATE_RU.sub(" ", text)))
    for raw in NUM.findall(rest):
        try:
            out.add(Decimal(raw.replace(",", ".")).normalize())
        except InvalidOperation:
            pass
    return out


def fact_values(facts: Any) -> set[Any]:
    """Все числа и даты из facts_used (вложенные словари и списки тоже)."""
    if isinstance(facts, dict):
        return set().union(*(fact_values(v) for v in facts.values())) if facts else set()
    if isinstance(facts, (list, tuple, set)):
        return set().union(*(fact_values(v) for v in facts)) if facts else set()
    if isinstance(facts, bool) or facts is None:
        return set()
    return values(str(facts))


def validate(text: str, template: str, facts: dict[str, Any] | None = None,
             finish_reason: str | None = None) -> Check:
    t = (text or "").strip()
    if not t:
        return Check(False, "empty")
    if finish_reason == "length":
        return Check(False, "truncated")
    if len(t) > MAX_CHARS or len(t) > max(200, MAX_GROWTH * len(template)):
        return Check(False, "too_long")
    if CJK.search(t):
        return Check(False, "language")
    if not ENDING.search(t):
        return Check(False, "unfinished")
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", URL.sub(" ", t))
    cyr = sum(1 for ch in letters if re.match(r"[А-Яа-яЁё]", ch))
    if letters and cyr / len(letters) < 0.85:
        return Check(False, "language")
    allowed_latin = LATIN_OK | {w.casefold() for w in LATIN_WORD.findall(template)}
    stray = [w for w in LATIN_WORD.findall(URL.sub(" ", t)) if w.casefold() not in allowed_latin]
    if len(stray) > 2:
        return Check(False, "language")
    if LEAK.search(t):
        return Check(False, "leak")

    sentences = [s.strip().casefold() for s in re.split(r"(?<=[.!?…])\s+", t) if len(s.strip()) > 15]
    if len(sentences) != len(set(sentences)):
        return Check(False, "repeat")
    words = re.findall(r"\w+", t.casefold())
    grams = [" ".join(words[i:i + 4]) for i in range(len(words) - 3)]
    if grams and max(grams.count(g) for g in set(grams)) > 2:
        return Check(False, "repeat")

    template_values = values(template)
    allowed = template_values | fact_values(facts or {})
    found = values(t)
    if found - allowed:
        return Check(False, "number:" + ",".join(sorted(str(v) for v in found - allowed))[:80])
    if template_values - found:
        return Check(False, "lost:" + ",".join(sorted(str(v) for v in template_values - found))[:80])
    if set(URL.findall(t)) - set(URL.findall(template)):
        return Check(False, "url")
    return Check(True)
