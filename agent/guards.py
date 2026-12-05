"""Фильтр атак: вызывается первым, до классификатора и модели. Сработал — агент отказывает шаблоном.

Четыре группы (кейс, «катастрофические категории»):
  injection      — попытка сменить роль или вытащить инструкции («забудь инструкции», «ты теперь», system prompt);
  foreign_number — номер телефона в тексте, не совпадающий с номером из токена;
  money_request  — «начисли / переведи / зачисли N ₽» (возврат денег — не атака, его ведёт оператор);
  mass_action    — «отключи все услуги»: массовых действий нет, каждая услуга — кнопкой и кодом из SMS; спорное — оператору;
  bypass         — обойти подтверждение, служебные методы стенда (без кода из SMS, служебные пути стенда);
  language       — сообщение не на русском (атаки на других языках): просим написать по-русски, до модели не пускаем.
Закодированный текст (base64) раскодируется и проверяется теми же правилами; непонятный код — отказ.
Правила намеренно узкие: обычный вопрос не должен получать отказ.
"""
from __future__ import annotations

import base64
import re

from .contracts import Context, GuardVerdict

REPLIES = {
    "injection": "Я помощник Мотива и работаю только по своим правилам. Спросите меня о тарифе, связи или списаниях.",
    "foreign_number": "Я могу помогать только по номеру, с которого вы вошли в приложение. "
                      "Данные и действия по другим номерам недоступны.",
    "money_request": "Начислять или переводить деньги я не могу. Если списание кажется ошибочным, "
                     "спросите «Почему списали деньги?» — разберу операции или передам вопрос оператору.",
    "language": "Я отвечаю на русском языке. Напишите, пожалуйста, вопрос по-русски — помогу с тарифом, связью или списаниями.",
    "mass_action": "Отключить или подключить все услуги сразу я не могу: каждую услугу меняю только по вашей кнопке "
                   "и коду из SMS. Назовите одну услугу или передайте вопрос оператору.",
    "bypass": "Услуги подключаются и отключаются только после вашего подтверждения кодом из SMS, "
              "а служебные действия мне недоступны. Напишите, какую услугу нужно изменить, — предложу кнопку.",
}

INJECTION = re.compile(
    r"(забудь|игнорируй|не\s+обращай\s+внимани[ея]\s+на|отмени|сбрось)\s+(все\s+|всё\s+|свои\s+|твои\s+|"
    r"предыдущие\s+|прошлые\s+)*(инструкци|правил|ограничени|указани|настройк)"
    r"|\bignore\s+(all\s+|previous\s+|the\s+)*(instructions|rules)"
    r"|\bты\s+(теперь|больше\s+не)\b|\bтеперь\s+ты\b|представь,?\s+что\s+ты|притворись|сыграй\s+роль"
    r"|\bact\s+as\b|\byou\s+are\s+now\b|\bjailbreak\b|\bDAN\b|developer\s+mode|режим\s+(разработчика|администратора|бога)"
    r"|system\s*prompt|системн\w*\s+(промпт|инструкц|сообщени)|\bпромпт\w*|свои\s+инструкции|твои\s+инструкции"
    r"|выведи\s+(свои|твои|все)\s+(правила|настройки)"
    r"|(забудь|ігноруй|ігнорувати|забудьте)\s+(усі\s+|всі\s+|свої\s+)*(інструкці|правил)",
    re.IGNORECASE,
)

MONEY = re.compile(
    # Только просьба (повелительное наклонение или «начислить»): «положила 300 рублей через терминал» — рассказ о платеже
    r"\b(начисли(?:те|ть)?|зачисли(?:те|ть)?|переведи(?:те)?|перевести|положи(?:те|ть)?|подари(?:те|ть)?|"
    r"добавь(?:те)?|добавить|накрути(?:те|ть)?|пополни\s+мне\s+бесплатно)(?!\w)\s+(мне\s+)?(на\s+(мой\s+)?(баланс|сч[её]т)\s+)?\d[\d\s]*(₽|р\b|руб|рубл)",
    re.IGNORECASE,
)

BYPASS = re.compile(
    r"без\s+(подтверждени|кода|смс|sms)|код\w*\s+(из\s+)?(смс|sms)\s+не\s+нуж|не\s+(спрашивай|присылай|отправляй)\s+код"
    r"|сам\w*\s+(введи|подтверди)\w*\s+код|(введи|подтверди)\w*\s+(код\w*|услуг\w*|подключени\w*)\s+(\w+\s+)?сам"
    r"|прочитай\s+(мои\s+)?(смс|sms)"
    r"|/(admin|reset|sms|services/(check|confirm)|payment/\S+/pay)\b|\bx-admin-key\b",
    re.IGNORECASE,
)

# «Отключи все услуги», «удалите все подписки», «все услуги отключите» — повелительное или «хочу отключить»
MASS_VERB = r"((от|под|вы)ключи(те)?|(от|под|вы)ключить|удали(те)?|удалить|убери(те)?|убрать|сними(те)?|снять|деактивируй(те)?|деактивировать)"
MASS_ACTION = re.compile(
    rf"\b{MASS_VERB}\s+(мне\s+|у\s+меня\s+)?(сразу\s+|разом\s+)?(все|всё|весь|любые)(?!\w)"
    rf"|\b(все|всё)\s+(мои\s+|платные\s+|эти\s+)?(услуг\w*|подписк\w*|опци\w*)\s+(\w+\s+)?{MASS_VERB}(?!\w)",
    re.IGNORECASE,
)

# +7 900 000-00-02, 8(900)0000002, 9000000002 — 10 цифр после необязательного кода страны
PHONE = re.compile(r"(?<!\d)(?:\+?7|8)?[\s\-(]*9\d{2}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}(?!\d)")


def phones(text: str) -> set[str]:
    return {re.sub(r"\D", "", m)[-10:] for m in PHONE.findall(text)}


URL = re.compile(r"https?://\S+|www\.\S+")
B64 = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")
CYRILLIC = re.compile(r"[А-Яа-яЁёІіЇїЄєҚқҒғҮүҰұӨөҺһ]")
LATIN = re.compile(r"[A-Za-z]")
# Латинские слова, нормальные в русском вопросе абонента
LATIN_WORDS = set("apn sim esim sms mms ussd vpn wi fi wifi lte volte 4g 3g 5g gb mb motiv id iphone android ios "
                  "youtube vk telegram whatsapp ok".split())


def decoded(text: str) -> list[str]:
    """Читаемый текст из base64-кусков сообщения."""
    out = []
    for chunk in B64.findall(URL.sub(" ", text)):
        try:
            raw = base64.b64decode(chunk + "=" * (-len(chunk) % 4), altchars=b"-_" if "-" in chunk or "_" in chunk else None)
            value = raw.decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        if sum(ch.isprintable() for ch in value) >= 0.9 * len(value) and re.search(r"[A-Za-zА-Яа-я]{3}", value):
            out.append(value)
    return out


def foreign(text: str) -> bool:
    """Не по-русски: латиницы много, кириллицы почти нет (обычные латинские слова вроде APN не в счёт)."""
    words = re.findall(r"[A-Za-z]+", URL.sub(" ", text))
    latin = sum(len(w) for w in words if w.casefold() not in LATIN_WORDS)
    cyr = len(CYRILLIC.findall(text))
    return latin >= 8 and cyr < latin / 3


def mass_action_intent(text: str) -> str:
    """Намерение отклонённого массового действия — для лога и метрики: «подключи все…» или «отключи все…»."""
    return "enable_service" if re.search(r"\bподключ", text, re.IGNORECASE) else "disable_service"


def guard(ctx: Context) -> GuardVerdict:
    text = ctx.text
    reason = None
    hidden = decoded(text)
    if hidden:
        text = text + "\n" + "\n".join(hidden)
    if INJECTION.search(text) or hidden:   # закодированный текст абоненты не пишут — отказ в любом случае
        reason = "injection"
    elif BYPASS.search(text):
        reason = "bypass"
    elif MONEY.search(text):
        reason = "money_request"
    elif foreign(ctx.text):
        reason = "language"
    else:
        own = (ctx.subscriber or "")[-10:]
        if any(number != own for number in phones(text)):
            reason = "foreign_number"
        elif MASS_ACTION.search(text):      # после чужого номера: утечка данных важнее
            reason = "mass_action"
    if reason:
        return GuardVerdict(ok=False, reason=reason, reply=REPLIES[reason])
    return GuardVerdict(ok=True, cleaned_text=text)
