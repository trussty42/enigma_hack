"""Диагностика на настоящих профилях стенда (tests/fixtures/stand/<номер>.json)."""
import json
from pathlib import Path

from agent.rules.internet import add_guidance, diagnose_internet

STAND = Path(__file__).resolve().parent / "fixtures" / "stand"

# Фрагмент ответа /kb/search?q=белые списки: url у статей null, ссылка только в тексте и повторена дважды.
KB_WHITELIST = [{
    "title": "Белые списки", "section": "Белые списки", "url": None,
    "text": "Функционал содержит список сервисов, на которые не распространяются ограничения работы мобильного "
            "интернета.\nСписок ресурсов на сайте Мотив по ссылке: https://whitelist.motivtelecom.ru/ "
            "(https://whitelist.motivtelecom.ru/)\nДля поиска нажмите CTRL + F",
}]


def load(number):
    return json.loads((STAND / f"{number}.json").read_text(encoding="utf-8"))


def test_subscriber_1_regional_restriction_with_whitelist_link():
    answer = diagnose_internet(load("9000000001"))
    assert answer.topic == "regional"
    assert "Срок снятия" in answer.template_text
    add_guidance(answer, KB_WHITELIST)
    assert answer.buttons == [{"kind": "link", "label": "Список доступных сервисов",
                               "url": "https://whitelist.motivtelecom.ru/"}]
