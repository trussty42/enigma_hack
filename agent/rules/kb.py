"""Фрагмент статьи базы знаний стенда для ответа: первая статья по теме, обрезанная по строкам.

Текст статьи показываем как есть (модель его не переписывает: многострочные ответы она не трогает),
поэтому все числа в нём — из данных стенда.
"""
from __future__ import annotations

MAX_CHARS = 600


def snippet(articles: list[dict], markers: tuple[str, ...], max_chars: int = MAX_CHARS) -> str | None:
    """Первая статья, где в заголовке, разделе или тексте есть одно из слов markers (в нижнем регистре)."""
    for article in articles or []:
        if not isinstance(article, dict):
            continue
        text = str(article.get("text") or "").strip()
        where = " ".join(str(article.get(k) or "") for k in ("title", "section", "text")).casefold()
        if not text or not any(m in where for m in markers):
            continue
        out = ""
        for line in (line.strip() for line in text.splitlines()):
            if not line:
                continue
            if len(out) + len(line) > max_chars:
                break
            out += ("\n" if out else "") + line
        return out or text[:max_chars].rsplit(" ", 1)[0] + "…"
    return None
