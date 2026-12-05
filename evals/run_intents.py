"""Распознавание намерений: Macro-F1 на размеченном наборе «грязных» фраз (метрика кейса, ориентир ≥ 0,85).

    python evals/run_intents.py                 # тестовый набор (intents_test.jsonl), только регулярки
    python evals/run_intents.py --set dev       # набор для доводки правил (intents_dev.jsonl)
    python evals/run_intents.py -v              # плюс все ошибки
    LLM_CLASSIFY=1 LLM_BASE_URL=http://localhost:8090/v1 python evals/run_intents.py   # регулярки + модель

Два набора: dev — на нём ищем ошибки и правим правила; test — только измеряем, правила под него не подгоняем.
Фраза проходит тот же путь, что в агенте: guard → classify (регулярки, при LLM_CLASSIFY=1 — модель для
неузнанного). Профиль — tests/fixtures/stand/9000000001.json (каталог услуг для «что такое мелодия вместо гудка»).

Метки: 15 намерений кейса + other (про Мотив, но вне 15: перенос номера, оператор), unclear (невнятно),
offtopic (постороннее). Отказ фильтра атак — метка refuse (в наборе таких фраз нет, это всегда ошибка).
Macro-F1 считается по 15 намерениям кейса (главная цифра) и по всем меткам. Формат строки набора:
{"text": "...", "label": "check_balance", "prev": "предыдущий вопрос абонента (необязательно)"}
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import classify_llm, guards, pipeline  # noqa: E402
from agent.contracts import Context, Message, Topic  # noqa: E402
from agent.llm import track_usage  # noqa: E402

SETS = {"test": Path(__file__).with_name("intents_test.jsonl"), "dev": Path(__file__).with_name("intents_dev.jsonl")}
PROFILE = json.loads((ROOT / "tests" / "fixtures" / "stand" / "9000000001.json").read_text(encoding="utf-8"))
SERVICE = "9000000001"
INTENTS = ["internet_down", "tariff_info", "no_connection", "dispute_charge", "payment_missing", "block_unblock",
           "slow_internet", "change_tariff", "disable_service", "roaming", "settings_modem", "charge_date",
           "package_limit", "enable_service", "check_balance"]
TARGET = 0.85


async def predict(row: dict) -> tuple[str, str]:
    """Метка и ступень (fast / llm / guard), как их определил бы агент."""
    history = [Message("user", row["prev"]), Message("assistant", "…")] if row.get("prev") else []
    ctx = Context(text=row["text"], history=history, token="Bearer test", subscriber=SERVICE)
    verdict = pipeline.guard(ctx)
    if not verdict.ok:
        # «Отключи все услуги»: намерение распознано, а действие отклонено как спорное — считаем намерение
        if verdict.reason == "mass_action":
            return guards.mass_action_intent(row["text"]), "guard"
        return "refuse", "guard"

    async def profile() -> dict:
        return PROFILE

    task = asyncio.ensure_future(profile())
    cls = await pipeline.classify(ctx, verdict.cleaned_text or ctx.text, None, {}, task)
    if cls.topic is Topic.OFFTOPIC:
        return "offtopic", cls.stage
    if cls.topic is Topic.UNCLEAR or not cls.intents:
        return "unclear", cls.stage
    return cls.intents[0].value, cls.stage


def f1_table(pairs: list[tuple[str, str]], labels: list[str]) -> dict[str, tuple[float, float, float, int]]:
    out = {}
    for lab in labels:
        tp = sum(1 for g, p in pairs if g == lab and p == lab)
        fp = sum(1 for g, p in pairs if g != lab and p == lab)
        fn = sum(1 for g, p in pairs if g == lab and p != lab)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        out[lab] = (prec, rec, f1, tp + fn)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", choices=sorted(SETS), default="test")
    ap.add_argument("-v", "--verbose", action="store_true", help="печатать все ошибки")
    ap.add_argument("--strict", action="store_true", help="код выхода 1, если Macro-F1 ниже 0,85")
    args = ap.parse_args(argv)

    rows = [json.loads(line) for line in SETS[args.set].read_text(encoding="utf-8").splitlines() if line.strip()]

    usages = []

    async def run_all() -> list[tuple[str, str]]:
        out = []
        for r in rows:
            usages.append(track_usage())       # токены модели на каждую фразу
            out.append(await predict(r))
        return out

    preds = asyncio.run(run_all())
    pairs = [(r["label"], p) for r, (p, _) in zip(rows, preds)]
    stages = Counter(s for _, s in preds)

    labels_all = INTENTS + [lab for lab in ("other", "unclear", "offtopic") if any(g == lab for g, _ in pairs)]
    table = f1_table(pairs, labels_all)
    present = [lab for lab in INTENTS if table[lab][3]]
    macro15 = sum(table[lab][2] for lab in present) / len(present)
    macro_all = sum(table[lab][2] for lab in labels_all if table[lab][3]) / sum(1 for lab in labels_all if table[lab][3])
    accuracy = sum(1 for g, p in pairs if g == p) / len(pairs)

    mode = "регулярки + модель" if classify_llm.enabled() else "только регулярки (LLM_CLASSIFY=0)"
    print(f"Набор: {SETS[args.set].name}, фраз: {len(rows)}; режим: {mode}; ступени: {dict(stages)}\n")
    print(f"{'метка':<16} {'точн.':>6} {'полн.':>6} {'F1':>6} {'фраз':>5}")
    for lab in labels_all:
        p, r, f, n = table[lab]
        print(f"{lab:<16} {p:6.2f} {r:6.2f} {f:6.2f} {n:5d}")

    errors = [(r, g, p) for r, (g, p) in zip(rows, pairs) if g != p]
    confusions = Counter((g, p) for _, g, p in errors)
    print("\nЧастые ошибки (эталон → ответ):")
    for (g, p), n in confusions.most_common(10):
        print(f"  {g} → {p}: {n}")
    if args.verbose:
        print("\nВсе ошибки:")
        for r, g, p in errors:
            prev = f"  [после: «{r['prev']}»]" if r.get("prev") else ""
            print(f"  {g:<15} → {p:<15} {r['text']}{prev}")

    ok = macro15 >= TARGET
    print(f"\n{'OK  ' if ok else 'FAIL'} Macro-F1 по 15 намерениям: {macro15:.3f} (цель {TARGET})")
    print(f"     Macro-F1 по всем меткам:      {macro_all:.3f}")
    print(f"     Доля точных совпадений:       {accuracy:.3f}")
    calls = sum(u.calls for u in usages)
    if calls:
        tokens = sum(u.total_tokens for u in usages)
        ms = sorted(u.llm_ms for u in usages if u.calls)
        print(f"     Модель: {calls} вызовов на {len(rows)} фраз, в среднем {tokens / calls:.0f} токенов на вызов, "
              f"медиана {ms[len(ms) // 2]:.0f} мс")
    return 1 if args.strict and not ok else 0


if __name__ == "__main__":
    sys.exit(main())
