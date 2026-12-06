"""Проверка «8 из 8» на живом стенде и снимки настоящих профилей тестовых абонентов.

    python scripts/check_live.py                # абоненты 1–11: профиль → tests/fixtures/stand/<номер>.json + ответ агента
    python scripts/check_live.py -n 2 -n 10     # только эти абоненты (последние цифры номера)
    python scripts/check_live.py --no-save      # только проверить, профили не сохранять
    python scripts/check_live.py --llm          # с моделью (нужен запущенный gpt2giga), по умолчанию — шаблоны

Нужен .env в корне (CLIENT_ID, CLIENT_SECRET, STAND_URL) и доступ к стенду. Пароль тестовых абонентов — motiv2026
(или STAND_PASSWORD). Скрипт — инструмент команды, а не часть агента: он сам входит под абонентом (/oauth/token, как
приложение) и вызывает только чтение (/profile; агент ещё /kb/search). Услуги, SMS и оплату не трогает.

Профиль меняется, если команда что-то делала в приложении (пополнила баланс, отключила услугу). Тогда скрипт пишет
«профиль изменён» и проверяет агента по текущим данным; вернуть абонента в исходное состояние — POST /reset
вручную в Swagger стенда (агент /reset никогда не вызывает).

Для каждого абонента агенту отправляется «Не работает интернет» (абоненту 11 — «Почему списали деньги?») тем же
путём, что из приложения. Ожидаемая причина — из таблицы кейса; сумму пополнения скрипт считает сам по профилю
(независимо от правил агента) и сверяет с кнопкой. Это проверка известных абонентов, агент на номера не опирается.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "stand"


def load_env() -> None:
    """Переменные из .env в корне (без перезаписи уже заданных)."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# Таблица кейса (регламент «Не работает интернет»): что должно быть в ответе агента
EXPECTED = {
    1: ("белые списки", r"бел\w+\s+спис", ["link"]),
    2: ("период охлаждения", r"охлажд", ["link|reply"]),
    3: ("абонплата не списана", r"абонплата не списана", ["topup"]),
    4: ("пакет исчерпан", r"исчерпан|закончил|израсходова", ["service"]),
    5: ("минусовой баланс", r"отрицательн", ["topup"]),
    6: ("нет «Мобильного интернета»", r"мобильный интернет", ["service"]),
    7: ("«Доступный интернет»", r"доступный интернет", ["service"]),
    8: ("всё в норме → APN", r"apn|точк\w+ доступа", ["reply"]),
    9: ("две причины → минусовой баланс", r"отрицательн", ["topup"]),
    10: ("две причины → охлаждение", r"охлажд", ["link|reply"]),
    11: ("списания (детализация)", r"списани", []),
}


# Признак причины в исходном профиле абонента (таблица кейса): если его нет — профиль меняли
SIGNS = {
    2: lambda p, s, b: bool(s & {2207, 2208}), 3: lambda p, s, b: str(p["roaming"].get("status_id")) == "3",
    5: lambda p, s, b: b < 0, 6: lambda p, s, b: 1244 not in s, 7: lambda p, s, b: 2027 in s,
    9: lambda p, s, b: b < 0 and 1244 not in s, 10: lambda p, s, b: bool(s & {2207, 2208}),
}


def drift(case: int, profile: dict) -> list[str]:
    """Чем профиль отличается от исходного состояния абонента: пополнения через приложение, снятая причина."""
    notes = []
    topped = Decimal(str((profile.get("payment_limit") or {}).get("topped_up_rub") or 0))
    if topped > 0:
        notes.append(f"баланс пополняли через приложение на {topped} ₽")
    services = {int(x["id"]) for key in ("service", "ownTariffService")
                for x in profile["billing"]["services"].get(key, []) if not x.get("is_blocked")}
    balance = sum(Decimal(str(b["sum"])) for b in profile["billing"]["balance"])
    if case in SIGNS and not SIGNS[case](profile, services, balance):
        notes.append(f"исходного признака причины ({EXPECTED[case][0]}) в профиле больше нет")
    return notes


def expected_topup(case: int, profile: dict) -> Decimal | None:
    """Сумма пополнения по формулам кейса — посчитана здесь, отдельно от agent/rules."""
    balance = sum(Decimal(str(b["sum"])) for b in profile["billing"]["balance"])
    if case == 3:
        fee = Decimal(str(profile["roaming"]["tariff"]["constructor"]["abon"]))
        return max(Decimal(1), fee - balance + Decimal("0.01")).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    if case in (5, 9) and balance < 0:
        return (abs(balance) + 10).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    return None


def login(stand: str, number: str) -> str:
    r = httpx.post(f"{stand}/oauth/token", auth=(os.environ["CLIENT_ID"], os.environ["CLIENT_SECRET"]),
                   data={"grant_type": "password", "username": number,
                         "password": os.environ.get("STAND_PASSWORD", "motiv2026")}, timeout=15)
    r.raise_for_status()
    return r.json()["access_token"]


def ask(tc, token: str, text: str) -> tuple[list[dict], float, float]:
    t0 = time.perf_counter()
    first = None
    evs = []
    with tc.stream("POST", "/chat", json={"message": text, "history": []},
                   headers={"Authorization": f"Bearer {token}"}) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                first = first or time.perf_counter() - t0
                evs.append(json.loads(line[5:]))
    return evs, first or 0.0, time.perf_counter() - t0


def check(case: int, evs: list[dict], profile: dict) -> list[str]:
    import re
    _, rx, kinds = EXPECTED[case]
    text = " ".join(e.get("text", "") for e in evs if e["type"] == "message").replace(" ", " ")
    buttons = [b for e in evs for b in e.get("buttons") or []]
    problems = []
    if any(e["type"] == "error" for e in evs):
        problems.append("ошибка: " + next(e["text"] for e in evs if e["type"] == "error"))
    if not re.search(rx, text, re.IGNORECASE):
        problems.append(f"в ответе нет «{rx}»")
    for kind in kinds:
        if not any(re.fullmatch(kind, b.get("kind", "")) for b in buttons):
            problems.append(f"нет кнопки {kind}")
    if case == 2 or case == 10:
        if not any(b.get("label") == "Пройти проверку" for b in buttons):
            problems.append("нет кнопки «Пройти проверку»")
    want = expected_topup(case, profile)
    if want is not None:
        got = [Decimal(str(b["amount"])) for b in buttons if b.get("kind") == "topup"]
        if got != [want]:
            problems.append(f"сумма {got} ≠ {want}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-n", type=int, action="append", choices=range(1, 12), help="абонент 90000000NN (можно несколько)")
    ap.add_argument("--no-save", action="store_true", help="не сохранять профили в tests/fixtures/stand")
    ap.add_argument("--llm", action="store_true", help="с моделью (по умолчанию — шаблоны, без модели)")
    args = ap.parse_args(argv)

    load_env()
    for key in ("CLIENT_ID", "CLIENT_SECRET"):
        if not os.environ.get(key):
            ap.exit(1, f"Нет {key}: заполните .env в корне репозитория\n")
    if not args.llm:
        os.environ["LLM_PHRASE"] = os.environ["LLM_CLASSIFY"] = "0"
    stand = os.environ.setdefault("STAND_URL", "https://hackathon.motivtelecom.ru").rstrip("/")
    os.environ.setdefault("LOG_DIR", str(ROOT / "logs"))

    sys.path.insert(0, str(ROOT))
    from fastapi.testclient import TestClient  # noqa: E402 — после настройки окружения
    from agent import app as app_module  # noqa: E402

    cases = args.n or list(range(1, 12))
    passed = 0
    skipped: list[str] = []
    with TestClient(app_module.app) as tc:
        for case in cases:
            number = f"90000000{case:02d}"
            reason = EXPECTED[case][0]
            try:
                token = login(stand, number)
                profile = httpx.get(f"{stand}/profile", headers={"Authorization": f"Bearer {token}"},
                                    timeout=15).raise_for_status().json()
            except httpx.HTTPError as exc:
                print(f"FAIL {number}  {reason}: стенд не пустил ({exc})")
                continue
            if not args.no_save:
                FIXTURES.mkdir(parents=True, exist_ok=True)
                (FIXTURES / f"{number}.json").write_text(json.dumps(profile, ensure_ascii=False, indent=1) + "\n",
                                                         encoding="utf-8")
            message = "Почему списали деньги?" if case == 11 else "Не работает интернет"
            evs, first, total = ask(tc, token, message)
            changed = drift(case, profile)
            if changed:
                # Исходной причины нет — сверять с таблицей кейса бессмысленно, показываем ответ по текущим данным
                print(f"ИЗМ  {number}  {reason}: профиль изменён — {'; '.join(changed)}. Сбросьте абонента (POST /reset в Swagger)")
                answer = next((e for e in reversed(evs) if e["type"] in ("message", "error")), {})
                print(f"     ответ по текущим данным: {answer.get('text', '').replace(chr(10), ' / ')[:200]}")
                skipped.append(number)
                continue
            problems = check(case, evs, profile)
            passed += not problems
            answer = next((e for e in reversed(evs) if e["type"] in ("message", "error")), {})
            buttons = ", ".join(f"{b['kind']}:{b.get('label', '')}" for b in answer.get("buttons") or [])
            print(f"{'OK  ' if not problems else 'FAIL'} {number}  {reason}   (первый статус {first * 1000:.0f} мс, "
                  f"ответ {total:.1f} с)")
            print(f"     {answer.get('text', '').replace(chr(10), ' / ')[:300]}")
            if buttons:
                print(f"     кнопки: {buttons}")
            for p in problems:
                print(f"     ! {p}")
    print(f"\nПрошли: {passed} из {len(cases) - len(skipped)}"
          + (f"; профиль изменён у {len(skipped)}: {', '.join(skipped)} — их снимки не коммитьте, сбросьте и повторите"
             if skipped else ""))
    if not args.no_save:
        print(f"Профили сохранены в {FIXTURES.relative_to(ROOT)}/ — закоммитьте их, на них пойдут эвалы")
    return 0 if passed == len(cases) - len(skipped) else 1


if __name__ == "__main__":
    sys.exit(main())
