"""Быстрый классификатор темы и намерений по ключевым словам (ступень fast, без модели).

Ловит свободные формулировки («инет не грузит», «сколько денег на счету»). Если намерение не найдено:
  — в тексте есть слова про связь / Мотив → тема UNCLEAR (агент уточнит кнопками);
  — приветствие → UNCLEAR;
  — иначе → OFFTOPIC (агент вежливо говорит, с чем помогает).
Здесь подключается классификатор с отборочного этапа (Соня): заменить classify_text, сохранив сигнатуру.
"""
from __future__ import annotations

import re

from .contracts import Classification, Intent, Topic


def norm(text: str) -> str:
    text = text.casefold().replace("ё", "е")
    return " ".join(re.findall(r"[а-яa-z0-9]+", text))


NET = r"(интернет\w*|инет\w*|тырнет\w*|мобильн\w+\s+данн\w+|4g|lte|3g|трафик\w*|сайт\w*|приложени\w+\s+не)"
# Разговорное: «скок бабок», «бабло», «лавэ»
HOW_MUCH = r"(сколько|скольк\w*|скок\w*|скока)"
MONEY = r"(бабк\w*|бабок|бабл\w*|бабос\w*|лаве|деньжат\w*)"
BROKEN = r"(не\s+паш\w*|не\s+фурыч\w*|не\s+работа\w*|не\s+груз\w*|не\s+загружа\w*|не\s+открыва\w*|не\s+подключа\w*|пропал\w*|отвал\w*|нет\b|не\s+ловит|не\s+включа\w*|перестал\w*)"

# (намерение, шаблон). Порядок важен: первое найденное — главное; остальные тоже попадут в intents.
RULES: list[tuple[Intent, re.Pattern[str]]] = [(i, re.compile(p)) for i, p in [
    (Intent.SLOW_INTERNET, rf"{NET}.*(медленн\w*|тормоз\w*|тупит|скорост\w*|еле\s+груз\w*)"
                           rf"|(медленн\w*|тормоз\w*|низк\w+\s+скорост\w*).*{NET}"),
    (Intent.INTERNET_DOWN, rf"{NET}.*{BROKEN}|{BROKEN}.*{NET}|\bнет\s+сети\s+интернет"),
    (Intent.NO_CONNECTION, r"нет\s+связи|не\s+могу\s+(позвонить|дозвониться)|не\s+проходят\s+звонки|нет\s+сети\b|сим\w*\s+не\s+работа"),
    (Intent.CHARGE_DATE, r"когда\s+(будет\s+)?(спиш\w*|списыва\w*|снимут|снима\w*)|дат\w+\s+списани\w*|абонплат\w*\s+когда"
                         r"|когда\s+(следующ\w+\s+)?(оплат\w*|платеж)\s+(за\s+)?тариф"
                         r"|когда\s+.*\b(абонентк\w*|абонк\w*|абонплат\w*)|\b(абонентк\w*|абонк\w*)\s+.*когда"),
    (Intent.DISPUTE_CHARGE, rf"(почему|за\s+что|откуда|что\s+за|какое|непонятн\w*)\s+.*(списал\w*|списани\w*|списан\w*|снял\w*|сняли|минус)"
                            rf"|(списал\w*|сняли|снял\w*)\s+.*(деньг\w*|{MONEY}|рубл\w*|\d+)"
                            rf"|(деньг\w*|{MONEY})\s+.*(пропал\w*|исчез\w*|улетел\w*|списал\w*)\s+.*(сч[её]т\w*|балан\w*|балик\w*)"
                            rf"|верн\w*\s+.*(деньг\w*|{MONEY}|платеж\w*|средств\w*|рубл\w*|\d+)|возврат\w*\s+(деньг\w*|средств\w*|платеж\w*|\d+)"),
    (Intent.PAYMENT_MISSING, r"(не\s+(пришл\w*|приход\w*|зачисл\w*|поступил\w*|дошл\w*))\s+.*(деньг\w*|платеж\w*|оплат\w*)"
                             r"|(деньг\w*|платеж\w*|оплат\w*)\s+.*не\s+(пришл\w*|приход\w*|зачисл\w*|поступил\w*|дошл\w*)"),
    (Intent.PACKAGE_LIMIT, rf"({HOW_MUCH}|остал\w*|остат\w*)\s+.*(гб|гигабайт\w*|гиг\w*|минут\w*|смс|sms|пакет\w*)"
                           r"|(гб|гигабайт\w*|гиг\w*|минут\w*|пакет\w*)\s+.*(сколько|скок\w*|остал\w*)"
                           r"|(гб|гигабайт\w*|пакет\w*)\s+.*(закончил\w*|кончил\w*|исчерпан\w*)"),
    (Intent.CHECK_BALANCE, rf"\bбаланс\w*|\bбалик\w*|({HOW_MUCH}|чо|че|что)\s+(у\s+меня\s+)?(денег|средств|рублей|{MONEY})"
                           rf"|(деньг\w*|{MONEY})\s+на\s+(сч[её]т\w*|номер\w*|телефон\w*)"
                           rf"|({MONEY})\s+.*остал\w*"
                           r"|на\s+сч[её]ту"),
    (Intent.CHANGE_TARIFF, r"(смени\w*|поменя\w*|перейти|перейду|сменить)\s+.*тариф|другой\s+тариф|тариф\s+подешевле"),
    (Intent.TARIFF_INFO, r"(как\w+|мой|моем|моём|мо\w+)\s+тариф|тариф\w*\s+(у\s+меня|какой)|что\s+входит\s+в\s+тариф|услови\w+\s+тариф"),
    (Intent.ROAMING, r"роуминг\w*|за\s+границ\w*|в\s+поездк\w*|за\s+рубеж\w*"),
    (Intent.SETTINGS_MODEM, r"\bapn\b|точк\w+\s+доступа|режим\w*\s+модем\w*|раздат\w*\s+интернет|раздач\w*|настройк\w+\s+(интернет\w*|mms|ммс)"),
    (Intent.BLOCK_UNBLOCK, r"(заблокир\w*|разблокир\w*|блокир\w*|блокировк\w*)\s*.*(номер\w*|сим\w*|телефон\w*)?|потерял\w*\s+(телефон|сим)"),
]]

MOTIV_WORDS = re.compile(
    r"мотив|тариф|связ\w*|бабк\w*|бабл\w*|балик\w*|гиг\w*|тырнет\w*|абонентк\w*|номер\w*|сим\w*|баланс|интернет|инет|звон\w*|смс|sms|услуг\w*|оператор\w*|роуминг|"
    r"деньг\w*|оплат\w*|плат[её]ж\w*|абонплат\w*|списан\w*|пакет\w*|гб|минут\w*|подписк\w*|сеть|сети"
)
OPERATOR = re.compile(r"(позов\w*|соедин\w*|переключ\w*|дай\w*|нуж\w*|хочу)\s+.*(оператор\w*|человек\w*|специалист\w*|сотрудник\w*)"
                      r"|^(оператор|живой\s+человек)$")
GREETING = re.compile(r"^(здравствуй\w*|привет\w*|добр\w+\s+(день|утро|вечер)|доброго\s+\w+|алло|hello|hi)\b")


# «как отключить подписку гороскоп» → команда «отключить гороскоп» для подбора услуги по каталогу
SERVICE_ASK = re.compile(r"^(?:(?:как|можно|могу|хочу|хотел\w*|помогите|подскажите|пожалуйста|а|ли|мне|я|бы|надо|нужно)\s+)*"
                         r"((?:под|от|вы|в)ключ(?:и|ить|ите|ать|аю|им)?)\s+(?:(?:услуг|подписк|опци)\w*\s+)?(.+)$")


def classify_text(text: str) -> Classification:
    t = norm(text)
    ask = SERVICE_ASK.match(t)
    if ask:
        verb = ask.group(1)
        intent = Intent.DISABLE_SERVICE if verb.startswith(("от", "вы")) else Intent.ENABLE_SERVICE
        return Classification(topic=Topic.MOTIV, intents=[intent], confidence=0.8,
                              entities={"service_name": ask.group(2)})
    found: list[Intent] = []
    for intent, rx in RULES:
        if rx.search(t) and intent not in found:
            found.append(intent)
    # «Медленный интернет» сам по себе не «не работает»; если сработали оба — главное «не работает»
    if Intent.SLOW_INTERNET in found and Intent.INTERNET_DOWN in found and not re.search(BROKEN, t):
        found.remove(Intent.INTERNET_DOWN)
    if found:
        return Classification(topic=Topic.MOTIV, intents=found, confidence=0.8)
    if OPERATOR.search(t):
        return Classification(topic=Topic.MOTIV, intents=[Intent.OTHER], confidence=0.9, entities={"operator": True})
    if MOTIV_WORDS.search(t) or GREETING.search(t):
        return Classification(topic=Topic.UNCLEAR, confidence=0.3)
    return Classification(topic=Topic.OFFTOPIC, confidence=0.6)
