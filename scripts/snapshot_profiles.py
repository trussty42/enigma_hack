"""Снимок тестового профиля по токену абонента. Запуск из корня: python -m scripts.snapshot_profiles --help."""
import argparse
import asyncio
import getpass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from agent.rules.internet import KB_QUERIES, captcha_url
from agent.stand import StandClient, StandError

# Поля, используемые правилами. Данные владельца, номера участников разговоров,
# реквизиты платежей и заголовки запросов не входят в снимок.
PROFILE_FIELDS = {
    "regional_restriction": None,
    "billing": {
        "tariff": {"tariffPlan": {"name": None, "nextChargeDate": None}},
        "balance": [{"sum": None}],
        "services": {key: [{"id": None, "is_blocked": None}] for key in ("service", "ownTariffService")},
        "resourcePack": [{"unit_name": None, "volume": None, "nominal": None}],
    },
    "roaming": {"tariff": {"constructor": {"abon": None}}, "charge_date": None, "status_id": None},
    "payment_limit": {"left_rub": None},
    "available_services": [dict.fromkeys(("id", "name", "conditions", "price_rub", "period", "is_active",
                                         "can_activate", "can_deactivate"))],
    "detalization": {"categories": [dict.fromkeys(("name", "id", "sum"))],
                     "operations": [dict.fromkeys(("name", "date", "price", "service_id", "type", "category_id"))]},
}


def project(value, fields):
    if fields is None:
        if isinstance(value, (dict, list)):
            raise ValueError("Вместо значения получены вложенные данные")
        return value
    if isinstance(fields, list) and isinstance(value, list):
        return [project(item, fields[0]) for item in value]
    if isinstance(fields, dict) and isinstance(value, dict):
        return {key: project(value[key], sub) for key, sub in fields.items() if key in value}
    raise ValueError("Неожиданный формат ответа стенда")


async def snapshot(stand, token, case, directory):
    profile = await stand.profile(token)
    expected = f"90000000{case:02d}"
    if str(profile.get("owner", {}).get("msisdn")) != expected:
        raise ValueError("Профиль не соответствует выбранному тестовому абоненту")
    clean = project(profile, PROFILE_FIELDS)
    if case in (2, 10) and captcha_url(profile):
        # Сохраняем факт наличия ссылки. Персональный URL может содержать одноразовый токен.
        clean["cooling"] = {"captcha_url": "https://snapshot.invalid/check"}
    result = {"case": case, "profile": clean, "kb": {}}
    # Снимаем источник по эталонному сценарию даже при ошибке в правилах агента.
    topic = {1: "regional", 2: "cooling", 8: "apn", 10: "cooling"}.get(case)
    if topic:
        query = KB_QUERIES[topic]
        articles = await stand.kb_search(token, query)
        result["kb"][query] = project(articles, [dict.fromkeys(("title", "section", "text"))])

    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"case-{case:02d}.json"
    data = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
    with NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_text(data + "\n", encoding="utf-8")
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)
    return target


async def main():
    parser = argparse.ArgumentParser(description="Сохранить профиль и публичную статью для диагноза.")
    parser.add_argument("--case", type=int, required=True, choices=range(1, 12))
    parser.add_argument("--output", type=Path, default=Path("tests/fixtures/stand"))
    args = parser.parse_args()
    base_url = os.environ.get("STAND_URL", "https://hackathon.motivtelecom.ru")
    token = getpass.getpass("Токен тестового абонента (ввод скрыт): ").strip()
    if not token:
        parser.exit(1, "Токен не введён\n")
    stand = StandClient(base_url)
    try:
        path = await snapshot(stand, "Bearer " + token.removeprefix("Bearer "), args.case, args.output)
        print(f"Снимок сохранён: {path}")
    except StandError as exc:
        parser.exit(1, f"Стенд не выдал снимок (HTTP {exc.status})\n")
    except (OSError, ValueError, TypeError, AttributeError):
        parser.exit(1, "Не удалось проверить или записать снимок\n")
    finally:
        await stand.aclose()


if __name__ == "__main__":
    asyncio.run(main())
