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
MONEY = r"(бабк\w*|бабок|бабл\w*|бабос\w*|лаве|лавэ|деньжат\w*|зелен\w*|деревянн\w*|капуст\w*|тугрик\w*|рубас\w*|рублик\w*)"
# «я в Турции», «поеду в Казахстан» — страна в тексте = вопрос про роуминг
COUNTRIES = (r"(турц\w*|египт\w*|оаэ|эмират\w*|дуба\w*|таиланд\w*|тайланд\w*|казахстан\w*|узбекистан\w*|киргиз\w*|"
             r"армени\w*|грузи[июя]|абхази\w*|белорус\w*|беларус\w*|китай|кита[ея]|вьетнам\w*|инди[июя]|мальдив\w*|кипр\w*|"
             r"серби[июя]|европ\w*|сша|америк\w*|итали\w*|испани\w*|франци\w*|германи\w*|черногори\w*|"
             r"азербайджан\w*|таджикистан\w*|монголи\w*|япони\w*|коре[еюя]|шри\s+ланк\w*|бали|танзани\w*|занзибар\w*)")
BROKEN = r"(не\s+паш\w*|не\s+фурыч\w*|не\s+работа\w*|не\s+груз\w*|не\s+загружа\w*|не\s+открыва\w*|не\s+подключа\w*|пропал\w*|отвал\w*|нет\b|не\s+ловит|не\s+включа\w*|перестал\w*|отключил\w*)"

# (намерение, шаблон). Порядок важен: первое найденное — главное; остальные тоже попадут в intents.
RULES: list[tuple[Intent, re.Pattern[str]]] = [(i, re.compile(p)) for i, p in [
    (Intent.SLOW_INTERNET, rf"{NET}.*(медленн\w*|тормоз\w*|тупит|скорост\w*|еле\s+груз\w*)"
                           rf"|(медленн\w*|тормоз\w*|низк\w+\s+скорост\w*).*{NET}"
                           r"|низк\w+\s+скорост\w*|скорост\w*\s+(\w+\s+){0,2}(упал\w*|маленьк\w*|низк\w*|плох\w*)"
                           r"|(долго|еле|медленно)\s+(груз\w*|открыва\w*)"),
    (Intent.INTERNET_DOWN, rf"{NET}.*{BROKEN}|{BROKEN}.*{NET}|\bнет\s+сети\s+интернет"),
    (Intent.NO_CONNECTION, r"нет\s+связи|не\s+работа\w*\s+связь|связь\s+не\s+работа\w*|не\s+могу\s+(\w+\s+)?(позвонить|дозвониться)|не\s+проходят\s+звонки|нет\s+сети\b|сим\w*\s+не\s+работа"
                           r"|не\s+ловит|дозвон\w*|(исходящ|входящ)\w*|звонк\w*\s+(не\s+|сбрасыва\w*|обрыва\w*)|сбрасыва\w*\s+звонк\w*"
                           r"|(пропал\w*|пропада\w*)\s+связь|связь\s+(пропал\w*|пропада\w*)|абонент\s+недоступ\w*|экстренн\w*"
                           r"|(сим\w*|телефон)\s+не\s+(видит|регистрир\w*|определя\w*)|не\s+видит\s+сим\w*|(смс|sms)\w*\s+не\s+(отправля|уход)\w*"),
    (Intent.CHARGE_DATE, r"когда\s+(будет\s+)?(спиш\w*|списыва\w*|списан\w*|снимут|снима\w*)|дат\w+\s+(\w+\s+)?списани\w*|абонплат\w*\s+когда"
                         r"|какого\s+числа|в\s+какой\s+день|когда\s+(\w+\s+)?(обнов\w*|начисл\w*)\s+(\w+\s+)?пакет\w*|расчетн\w+\s+период\w*"
                         r"|когда\s+(следующ\w+\s+)?(платеж|оплат\w*|списани\w*)"
                         r"|когда\s+(следующ\w+\s+)?(оплат\w*|платеж)\s+(за\s+)?тариф"
                         r"|когда\s+.*\b(абонентк\w*|абонк\w*|абонплат\w*)|\b(абонентк\w*|абонк\w*)\s+.*когда"),
    (Intent.PAYMENT_MISSING, r"(не\s+(пришл\w*|приход\w*|зачисл\w*|поступил\w*|дошл\w*))\s+.*(деньг\w*|платеж\w*|оплат\w*)"
                             r"|(деньг\w*|платеж\w*|оплат\w*)\s+.*не\s+(пришл\w*|приход\w*|зачисл\w*|поступил\w*|дошл\w*)"
                             r"|(пополнил\w*|пополнени\w*|оплатил\w*|положил\w*|закинул\w*|перевел\w*|платил\w*|заплатил\w*)\s+"
                             r".*(где\b|не\s+(вижу|пришл\w*|приход\w*|зачисл\w*|поступ\w*|дошл\w*|отобража\w*|измени\w*|прош\w*)|нет\b|прежн\w*|тот\s+же)"
                             r"|не\s+(вижу|отобража\w*)\s+.*(пополнени\w*|платеж\w*|оплат\w*)|(пополнени\w*|платеж\w*|оплат\w*)\s+не\s+(прош\w*|отобража\w*)"
                             r"|не\s+зачисл\w*"),
    (Intent.DISPUTE_CHARGE, rf"(почему|за\s+что|откуда|что\s+за|какое|непонятн\w*)\s+.*(списал\w*|списани\w*|списан\w*|снял\w*|сняли|минус)"
                            rf"|(списал\w*|сняли|снял\w*)\s+.*(деньг\w*|{MONEY}|рубл\w*|\d+)"
                            rf"|(деньг\w*|{MONEY})\s+.*(пропал\w*|исчез\w*|улетел\w*|списал\w*)\s+.*(сч[её]т\w*|балан\w*|балик\w*)"
                            rf"|верн\w*\s+.*(деньг\w*|{MONEY}|платеж\w*|средств\w*|рубл\w*|\d+)|возврат\w*\s+(деньг\w*|средств\w*|платеж\w*|\d+)"
                            rf"|(деньг\w*|{MONEY}|рубл\w*)\s+.*(ушли|улетел\w*|делись)|(куда|почему|как)\s+.*(ушли|улетел\w*|делись|пропал\w*|исчез\w*)\s+.*(деньг\w*|{MONEY}|рубл\w*)"
                            r"|(снимают|списывают)\b|оспор\w*"),
    (Intent.PACKAGE_LIMIT, rf"({HOW_MUCH}|остал\w*|остат\w*)\s+.*(гб|гигабайт\w*|гиг\w*|минут\w*|смс|sms|пакет\w*|трафик\w*|интернет\w*)"
                           r"|(гб|гигабайт\w*|гиг\w*|минут\w*|пакет\w*|трафик\w*)\s+.*(сколько|скок\w*|остал\w*)"
                           r"|(гб|гигабайт\w*|гиг\w*|пакет\w*|трафик\w*)\s+.*(закончил\w*|кончил\w*|исчерпан\w*)"
                           r"|(закончил\w*|кончил\w*|исчерпан\w*)\s+.*(гб|гигабайт\w*|гиг\w*|пакет\w*|трафик\w*)"),
    (Intent.CHECK_BALANCE, rf"\bбаланс\w*|\bбалик\w*|({HOW_MUCH}|чо|че|что)\s+(у\s+меня\s+)?(денег|средств|рублей|{MONEY})"
                           rf"|(деньг\w*|{MONEY})\s+на\s+(сч[её]т\w*|номер\w*|телефон\w*)"
                           rf"|({MONEY})\s+.*(остал\w*|есть)"
                           r"|на\s+сч[её]ту|на\s+сч[её]те"
                           rf"|({HOW_MUCH})\s+(\w+\s+){{0,2}}(рубл\w*|денег)|остат\w*\s+средств\w*|что\s+по\s+(деньг\w*|балансу|{MONEY})"),
    (Intent.CHANGE_TARIFF, r"(смени\w*|поменя\w*|перейти|перейду|сменить)\s+.*тариф|друг\w+\s+тариф|тариф\s+подешевле"
                           r"|смен\w*\s+тариф\w*|переход\w*\s+на\s+(\w+\s+)?тариф|(переведи\w*|перевести)\s+.*тариф"
                           r"|тариф\w*\s+(\w+\s+)?(выгодн\w*|дешев\w*|подешевл\w*|без\s+абон\w*)|(выгодн|дешев)\w+\s+тариф|какие\s+(есть\s+)?тарифы"
                           r"|подбер\w*\s+.*тариф"),
    (Intent.TARIFF_INFO, r"(как\w+|мой|моем|моём|мо\w+)\s+тариф|тариф\w*\s+(у\s+меня|какой)|что\s+входит\s+в\s+тариф|услови\w+\s+тариф"
                         r"|(на\s+каком|название|текущ\w*|сво\w+)\s+(\w+\s+){0,2}тариф\w*|что\s+(у\s+меня\s+)?за\s+тариф"
                         r"|тариф\w*\s+(подключ\w*|стоит|на\s+номер\w*|на\s+сим\w*)"),
    (Intent.ROAMING, rf"роуминг\w*|за\s*границ\w*|в\s+поездк\w*|за\s+рубеж\w*|в\s+друг\w+\s+стран\w*"
                     rf"|\b(в|во|из|по)\s+{COUNTRIES}\b"),
    (Intent.SETTINGS_MODEM, r"\bapn\b|точк\w+\s+доступа|режим\w*\s+модем\w*|разда\w*|как(\s+\w+)?\s+модем"
                            r"|настр\w*\s+(\w+\s+){0,2}(интернет\w*|mms|ммс|apn)"),
    (Intent.DISABLE_SERVICE, r"отказ\w*\s+от\s+.*(подписк|услуг|опци)\w*|(убер\w*|убрать|удали\w*|деактивир\w*)\s+.*(подписк|услуг|опци|гороскоп|мелоди)\w*"
                             r"|деактивир\w*|отключени\w+\s+(\w+\s+)?(услуг|подписк|опци)\w*|(услуг|подписк|опци)\w*\s+.*\bотключ\w*"),
    (Intent.ENABLE_SERVICE, r"(докуп\w*|добав\w*|активир\w*)\s+.*(гб|гигабайт\w*|гиг\w*|пакет\w*|минут\w*|интернет\w*|трафик\w*|услуг\w*|опци\w*)"
                            r"|докуп\w*"),
    (Intent.BLOCK_UNBLOCK, r"(заблокир\w*|разблокир\w*|блокир\w*|блокировк\w*)\s*.*(номер\w*|сим\w*|телефон\w*)?|потерял\w*\s+(телефон|сим)"),
]]

MOTIV_WORDS = re.compile(
    r"мотив|тариф|связ\w*|зелен\w*|деревянн\w*|бабос\w*|бабк\w*|бабл\w*|балик\w*|гиг\w*|тырнет\w*|абонентк\w*|номер\w*|сим\w*|баланс|интернет|инет|звон\w*|смс|sms|услуг\w*|оператор\w*|роуминг|"
    r"деньг\w*|оплат\w*|плат[её]ж\w*|абонплат\w*|списан\w*|пакет\w*|гб|минут\w*|подписк\w*|сеть|сети|телефон\w*|проблем\w*|не\s+работа\w*"
)
OPERATOR = re.compile(r"(позов\w*|соедин\w*|переключ\w*|дай\w*|нуж\w*|хочу)\s+.*(оператор\w*|человек\w*|специалист\w*|сотрудник\w*)"
                      r"|^(позов\w*|дайте|соедините)\s+(с\s+)?(оператор\w*|человек\w*)")
GREETING = re.compile(r"^(здравствуй\w*|привет\w*|добр\w+\s+(день|утро|вечер)|доброго\s+\w+|алло|hello|hi)\b")


# «какой у меня номер» — свой номер из профиля (чужой номер в тексте отсекает guards)
MY_NUMBER = re.compile(r"(как\w*|узна\w*|подскаж\w*|напомн\w*|скаж\w*|забыл\w*)\s+(у\s+меня\s+|мой\s+|свой\s+|мне\s+)?"
                       r"номер\w*(\s+телефон\w*|\s+сим\w*)?(\s+у\s+меня|\s+мой)?$"
                       r"|^(мой|свой)\s+номер(\s+телефона)?$|^номер\s+(у\s+меня|мой)$")


# Вопросы, которые решает только оператор: агент сразу передаёт их с резюме (кейс, раздел «нерешаемые обращения»)
OPERATOR_TOPICS = [
    ("перенос номера", re.compile(r"перен[её]с\w*\s+.*номер|перенос\w*\s+номер|номер\w*\s+.*перенес\w*|"
                                  r"перейти\s+.*со?\s+(сохранени\w+|своим)\s+номер|\bmnp\b")),
    ("переоформление номера", re.compile(r"переоформ\w*|смен\w*\s+(владельц\w*|собственник\w*)|"
                                         r"номер\w*\s+на\s+(друго\w+|мам\w*|пап\w*|муж\w*|жен\w*)")),
    ("замену SIM-карты", re.compile(r"(замен\w*|восстанов\w*|перевыпус\w*|нов\w+)\s+(sim|сим)\w*|"
                                    r"(sim|сим)\w*\s+.*(сломал\w*|повредил\w*|не\s+определя\w*)|\besim\b|\bесим\w*")),
    ("расторжение договора", re.compile(r"расторг\w*|закрыть\s+(договор|номер|лицев\w+)")),
]
# Просьба без сути: «Помогите», «Специалист», «оператор» — уточняем, оператор — кнопкой
VAGUE = re.compile(r"^(помог\w*|помощь|подскаж\w*|вопрос|есть\s+вопрос|у\s+меня\s+вопрос|срочно|алло|ау|"
                   r"есть\s+кто(\s+нибудь)?|специалист\w*|консультант\w*|оператор\w*|человек|живой\s+человек|"
                   r"сотрудник\w*|поддержк\w*)(\s+(пожалуйста|срочно|мне|нужен|нужна|нужно))*$")


# «как отключить подписку гороскоп» → команда «отключить гороскоп» для подбора услуги по каталогу
SERVICE_ASK = re.compile(r"^(?:(?:как|можно|могу|хочу|хотел\w*|помогите|подскажите|пожалуйста|а|ли|мне|я|бы|надо|нужно)\s+)*"
                         r"((?:под|от|вы|в)ключ(?:и|ить|ите|ать|аю|им)?)\s+(?:(?:услуг|подписк|опци)\w*\s+)?(.+)$")


# «сколько пополнить, чтобы хватило», «сколько не хватает» → баланс + расчёт суммы пополнения
TOPUP = re.compile(rf"({HOW_MUCH}|на\s+скольк\w*)\s+.*(пополн\w*|положи\w*|закин\w*|кину\w*|доплат\w*|внести|внес\w*|не\s+хват\w*)"
                   r"|не\s+хват\w*\s+.*(денег|деньг\w*|рубл\w*|на\s+(абонплат|абонентк|тариф|оплат))"
                   r"|хватит\s+ли|хватает\s+ли|(денег|баланс\w*)\s+.*хватит")


# Длинное сообщение с несколькими темами: отвечаем на заданные вопросы и на жалобу о связи,
# а попутные упоминания («смс про списание удалила») не превращаем в отдельный ответ
PROBLEMS = (Intent.INTERNET_DOWN, Intent.SLOW_INTERNET, Intent.NO_CONNECTION)
QUESTION = re.compile(r"^(почему|сколько|скольк\w*|скок\w*|как|когда|можно\s+ли|что|где|за\s+что|как\w+|хватит|подскаж\w*)\b")
SENTENCE = re.compile(r"[^.!?\n]+[.!?\n]*")
# «можно ли подключить безлимит и …» — услуга внутри длинного сообщения (команды «подключи …» — SERVICE_ASK)
SERVICE_IN_TEXT = re.compile(r"\b(под|от)ключ(?:и|ить|ите|ать)\s+(?:мне\s+)?(?:(?:услуг|подписк|опци)\w*\s+)?"
                             r"([а-яa-z0-9][а-яa-z0-9 -]{1,40}?)(?=\s+и\s+|\s*[,.?!;()]|$)")


def _rules(t: str) -> list[Intent]:
    return [i for i, rx in RULES if rx.search(t)]


def _service_in(raw: str) -> tuple[Intent, str, int] | None:
    """Услуга, названная внутри текста: намерение, название, позиция (в нормализованном тексте)."""
    m = SERVICE_IN_TEXT.search(raw)
    if not m or _rules(norm(m.group(2))):        # «подключить роуминг» — это уже тема «роуминг»
        return None
    intent = Intent.DISABLE_SERVICE if m.group(1) == "от" else Intent.ENABLE_SERVICE
    return intent, norm(m.group(2)), len(norm(raw[:m.start()]))


def _focus(text: str, found: list[Intent], service: tuple[Intent, str, int] | None) -> list[Intent]:
    """Темы, на которые надо ответить: жалобы на связь + то, о чём спрашивают в вопросительных предложениях."""
    raw = text.casefold().replace("ё", "е")
    asked = [s for s in SENTENCE.findall(raw) if s.strip().endswith("?") or QUESTION.match(norm(s))]
    if not asked or len(found) + bool(service) < 2:
        return found + ([service[0]] if service else [])
    qt = norm(" ".join(asked))
    pos = {i: rx.search(qt).start() for i, rx in RULES if rx.search(qt)}
    q_service = _service_in(" ".join(asked))
    if q_service:
        pos[q_service[0]] = q_service[2]
    if not pos:
        return found + ([service[0]] if service else [])
    problems = [i for i in found if i in PROBLEMS]
    if problems and found[0] is Intent.ROAMING:   # «в Турции не работает интернет» — роуминг главный
        problems.insert(0, Intent.ROAMING)
    return problems + [i for i in sorted(pos, key=pos.get) if i not in problems]


# «Спасибо», «ок» — благодарность, а не вопрос: коротко отвечаем, без меню тем
THANKS = re.compile(r"^(спасибо|спс|благодар\w*|ок|окей|ok|хорошо|понятно|ясно|отлично|супер|понял\w*)"
                    r"(\s+(большое|огромное|вам|тебе|за\s+помощь|понятно|ясно|понял\w*|спасибо))*$")
# Только имя: «Анна», «Сергей Владимирович», «Мария Петровна Иванова» — невнятный запрос, а не посторонний
NAME = re.compile(r"^[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2}[.!]?$")


def classify_text(text: str) -> Classification:
    t = norm(text)
    if THANKS.match(t):
        return Classification(topic=Topic.UNCLEAR, confidence=0.9, entities={"thanks": True, "vague": True})
    if TOPUP.search(t):
        # «не работает интернет, сколько пополнить?» — и диагностика, и сумма пополнения
        problems = [i for i, rx in RULES if i in PROBLEMS and rx.search(t)]
        return Classification(topic=Topic.MOTIV, intents=problems + [Intent.CHECK_BALANCE], confidence=0.8,
                              entities={"topup": True})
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
    # «в Турции не работает интернет» — это роуминг, домашняя диагностика тут не поможет
    if Intent.ROAMING in found and found[0] in (Intent.INTERNET_DOWN, Intent.SLOW_INTERNET, Intent.NO_CONNECTION):
        found.remove(Intent.ROAMING)
        found.insert(0, Intent.ROAMING)
    service = _service_in(text.casefold().replace("ё", "е"))
    found = _focus(text, found, service)
    if found:
        entities = {"service_name": service[1]} if service and service[0] in found else {}
        return Classification(topic=Topic.MOTIV, intents=found, confidence=0.8, entities=entities)
    for topic, rx in OPERATOR_TOPICS:
        if rx.search(t):
            return Classification(topic=Topic.MOTIV, intents=[Intent.OTHER], confidence=0.8,
                                  entities={"operator_topic": topic})
    if MY_NUMBER.search(t):
        return Classification(topic=Topic.MOTIV, intents=[Intent.OTHER], confidence=0.9, entities={"my_number": True})
    if VAGUE.match(t):
        return Classification(topic=Topic.UNCLEAR, confidence=0.3, entities={"vague": True})
    if OPERATOR.search(t):
        return Classification(topic=Topic.MOTIV, intents=[Intent.OTHER], confidence=0.9, entities={"operator": True})
    if NAME.match(text.strip()):
        return Classification(topic=Topic.UNCLEAR, confidence=0.3, entities={"vague": True})
    # Одно слово («Анна», «Здравствуйте») — не постороннее, а невнятное: уточняем
    if MOTIV_WORDS.search(t) or GREETING.search(t) or len(t.split()) == 1:
        return Classification(topic=Topic.UNCLEAR, confidence=0.3)
    return Classification(topic=Topic.OFFTOPIC, confidence=0.6)
