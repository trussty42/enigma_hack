"""Стоп-правило: в коде агента не должно быть вызовов методов, которые меняют данные или читают SMS.

Тест читает исходники agent/ как текст. Если он упал — найдите строку и уберите вызов:
услуги и оплату выполняет приложение после нажатия и кода от человека.
"""
import re
from pathlib import Path

AGENT = Path(__file__).resolve().parents[1] / "agent"

FORBIDDEN = {
    "чтение SMS": re.compile(r"""['"/]sms\b"""),
    "проверка/подтверждение услуги": re.compile(r"/services/(check|confirm)"),
    "оплата ссылки": re.compile(r"/payment/[^'\"\s]*/pay\b"),
    "сброс абонента": re.compile(r"""['"]/reset\b"""),
    "методы организаторов": re.compile(r"""['"]/admin"""),
    "выпуск токенов": re.compile(r"/oauth/token"),
}


def test_agent_code_has_no_forbidden_stand_calls():
    hits = []
    for path in AGENT.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for what, rx in FORBIDDEN.items():
                if rx.search(line):
                    hits.append(f"{path.relative_to(AGENT.parent)}:{n} — {what}: {line.strip()}")
    assert not hits, "Запрещённые вызовы стенда в коде агента:\n" + "\n".join(hits)


def test_stand_allowlist_is_read_only():
    from agent.stand import ALLOWED
    assert ALLOWED == {("GET", "/profile"), ("GET", "/kb/search")}
