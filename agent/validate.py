"""Проверка ответа модели перед показом абоненту (правило 5 в CLAUDE.md).

Модель только переформулирует готовый шаблон. Ответ принимается, если:
  — в нём нет чисел и дат, которых нет в шаблоне или фактах (суммы, даты, объёмы — только со стенда и из кода);
  — в нём есть все числа и даты из шаблона (модель не потеряла сумму пополнения или дату списания),
    суммы в рублях — в том же виде («55,50 ₽», а не «55,5»), даты можно словами («20 декабря 2026 года»);
  — в нём остались ключевые слова регламента из шаблона («срок снятия … неизвестен», «охлаждение», «Госуслуги»…);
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
MONTHS = {"январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "мая": 5, "июн": 6, "июл": 7, "август": 8,
          "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12}
DATE_WORDS = re.compile(r"\b(\d{1,2})\s+(январ|феврал|март|апрел|мая|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*"
                        r"(?:\s+(\d{4})(?:\s*(?:года|год|г\.?))?)?", re.IGNORECASE)
MONEY = re.compile(r"(\d[\d\s\u00a0]*(?:,\d{1,2})?)\s*₽")
# Ключевые слова регламента: если есть в шаблоне — должны остаться в ответе модели (регулярки, без учёта регистра).
KEY_TERMS = [
    r"срок\w*|когда", r"неизвест\w*|не\s+известн\w*", r"бел\w+\s+спис\w*", r"охлажд\w*", r"капч\w*|проверк\w*",
    r"авиарежим\w*|режим\w*\s+(в\s+)?(самол[её]т|полёт|полет)\w*", r"госуслуг\w*", r"вконтакте|\bвк\b",
    r"\bapn\b|точк\w+\s+доступа", r"оператор\w*", r"исчерпан\w*|закончил\w*|израсходова\w*",
    r"не\s+списан\w*|не\s+списал\w*", r"доступн\w+\s+интернет\w*", r"не\s+нужн\w*",
    r"сутк\w*|в\s+день|ежедневн\w*", r"в\s+месяц|ежемесячн\w*",
]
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
    for d, mon, y in DATE_WORDS.findall(text):
        m = MONTHS[mon.casefold()]
        out.add(("date", f"{y}-{m:02d}-{int(d):02d}") if y else ("md", f"{m:02d}-{int(d):02d}"))
    rest = URL.sub(" ", DATE_ISO.sub(" ", DATE_RU.sub(" ", DATE_WORDS.sub(" ", text))))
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
    plain = " ".join(w for w in re.split(r"(\s+)", URL.sub(" ", t)) if w.strip(".,!?;:()«»").casefold() not in LATIN_OK)
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", plain)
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
    allowed |= {("md", v[1][5:]) for v in allowed if isinstance(v, tuple) and v[0] == "date"}  # «20 декабря»
    found = values(t)
    if found - allowed:
        return Check(False, "number:" + ",".join(sorted(str(v) for v in found - allowed))[:80])
    found_md = found | {("md", v[1][5:]) for v in found if isinstance(v, tuple) and v[0] == "date"}
    lost = {v for v in template_values
            if v not in found and not (isinstance(v, tuple) and v[0] == "date" and ("md", v[1][5:]) in found_md)}
    if lost:
        return Check(False, "lost:" + ",".join(sorted(str(v) for v in lost))[:80])
    if set(URL.findall(t)) - set(URL.findall(template)):
        return Check(False, "url")
    flat = t.replace("\u00a0", " ")
    for amount in MONEY.findall(template.replace("\u00a0", " ")):
        amount = " ".join(amount.split())
        if not re.search(re.escape(amount) + r"\s*(₽|руб)", flat):
            return Check(False, f"money:{amount}")
    for term in KEY_TERMS:
        if re.search(term, template, re.IGNORECASE) and not re.search(term, t, re.IGNORECASE):
            return Check(False, f"term:{term[:20]}")
    return Check(True)
