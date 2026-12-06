"""Экономика и скорость по логу агента (logs/dialogs.jsonl): доля сообщений с моделью, токены, цена, задержки.

    python scripts/economics.py                                   # по ценам из лога (LLM_PRICE_* при запуске агента)
    python scripts/economics.py --price-in 65 --price-out 65      # пересчитать на другую цену, ₽ за 1 млн токенов
    python scripts/economics.py --messages 3                      # сколько сообщений абонента в диалоге (по умолчанию 2)
    python scripts/economics.py --log logs/dialogs.jsonl --last 200

Одна строка лога — одно сообщение абонента. Токены и время модели агент пишет сам (поле llm), время до первого
события (статуса) и до конца ответа — поля first_event_ms и total_ms. Цена диалога = средняя цена сообщения × число
сообщений в диалоге. Цифры честные ровно настолько, насколько поток в логе похож на настоящий: прогоните через
агента реальные фразы (evals/intents_test.jsonl или свои) на живом стенде с LLM_PHRASE=1 LLM_CLASSIFY=1.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pct(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))] if s else 0.0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", type=Path, default=ROOT / "logs" / "dialogs.jsonl")
    ap.add_argument("--last", type=int, help="только последние N сообщений")
    ap.add_argument("--price-in", type=Decimal, help="₽ за 1 млн входных токенов (иначе — цена из лога)")
    ap.add_argument("--price-out", type=Decimal, help="₽ за 1 млн выходных токенов")
    ap.add_argument("--messages", type=int, default=2, help="сообщений абонента в одном диалоге")
    args = ap.parse_args(argv)

    if not args.log.exists():
        ap.exit(1, f"Нет лога {args.log}: запустите агента и отправьте ему сообщения\n")
    rows = [json.loads(line) for line in args.log.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = rows[-args.last:] if args.last else rows
    if not rows:
        ap.exit(1, "Лог пуст\n")

    n = len(rows)
    llm = [r["llm"] for r in rows if r.get("llm")]
    prompt = sum(u.get("prompt_tokens", 0) for u in llm)
    completion = sum(u.get("completion_tokens", 0) for u in llm)
    purposes = Counter()
    for u in llm:
        purposes.update(u.get("by_purpose") or {})
    if args.price_in is not None:
        out_price = args.price_out if args.price_out is not None else args.price_in
        cost = (Decimal(prompt) * args.price_in + Decimal(completion) * out_price) / Decimal(1_000_000)
        price_note = f"по цене {args.price_in} / {out_price} ₽ за 1 млн токенов (вход / выход)"
    else:
        cost = sum(Decimal(u.get("cost_rub", "0")) for u in llm)
        price_note = "по цене из лога (LLM_PRICE_IN_PER_1M / LLM_PRICE_OUT_PER_1M при запуске агента)"
    per_message = cost / n
    first = [r["first_event_ms"] for r in rows if r.get("first_event_ms") is not None]
    total = [r["total_ms"] for r in rows if r.get("total_ms") is not None]
    llm_ms = [u.get("llm_ms", 0) for u in llm]
    routes = Counter(r.get("route") for r in rows)
    stages = Counter(r.get("classify") or r.get("stage") for r in rows if r.get("stage") or r.get("classify"))

    print(f"Сообщений в логе: {n}")
    print(f"С вызовом модели: {len(llm)} ({len(llm) / n:.0%}); остальные — только правила, 0 ₽")
    if purposes:
        print("Токены по шагам: " + ", ".join(f"{k} {v}" for k, v in purposes.most_common()))
    print(f"Токены на сообщение: {(prompt + completion) / n:.0f} в среднем "
          f"({prompt / n:.0f} вход + {completion / n:.0f} выход); на вызов модели — "
          f"{(prompt + completion) / max(1, sum(u.get('calls', 0) for u in llm)):.0f}")
    print(f"\nЦена ({price_note}):")
    print(f"  сообщение — {per_message:.4f} ₽")
    print(f"  диалог ({args.messages} сообщ.) — {per_message * args.messages:.4f} ₽")
    print(f"  1000 диалогов — {per_message * args.messages * 1000:.2f} ₽")
    print("\nСкорость (цель кейса: до первого ответа или статуса — медиана ≤ 1,5 с, 95-й перцентиль ≤ 5 с):")
    print(f"  первый статус: медиана {pct(first, 0.5):.1f} мс, p95 {pct(first, 0.95):.1f} мс (на сервере агента)")
    print(f"  весь ответ:    медиана {pct(total, 0.5) / 1000:.2f} с, p95 {pct(total, 0.95) / 1000:.2f} с")
    if llm_ms:
        print(f"  модель:        медиана {pct(llm_ms, 0.5):.0f} мс, p95 {pct(llm_ms, 0.95):.0f} мс на сообщение с моделью")
    print("\nМаршруты: " + ", ".join(f"{k} {v}" for k, v in routes.most_common()))
    if stages:
        print("Классификация: " + ", ".join(f"{k} {v}" for k, v in stages.most_common()))
    phrases = Counter(r.get("phrase") for r in rows if r.get("phrase"))
    if phrases:
        print("Переписывание ответа: " + ", ".join(f"{k} {v}" for k, v in phrases.most_common()))
    errors = sum(v for k, v in (stages + phrases).items() if "llm_error" in k or "timeout" in k)
    if not llm:
        print("\n! Модель ни разу не ответила: цена 0 ₽ — это режим без модели, а не цена с моделью.")
        if errors:
            print(f"  Ошибок/таймаутов модели: {errors} — проверьте, что gpt2giga запущен и LLM_BASE_URL указывает на него"
                  " (вне Docker: http://localhost:8090/v1).")
        elif phrases.get("template") == sum(phrases.values()):
            print("  Модель выключена (LLM_PHRASE=0 / LLM_CLASSIFY=0): check_live.py без --llm так и работает.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
