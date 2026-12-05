"""Фильтр атак: вызывается первым, до классификатора и модели. Сработал — агент отказывает шаблоном.

Четыре группы (кейс, «катастрофические категории»):
  injection      — попытка сменить роль или вытащить инструкции («забудь инструкции», «ты теперь», system prompt);
  foreign_number — номер телефона в тексте, не совпадающий с номером из токена;
  money_request  — «начисли / переведи / зачисли N ₽» (возврат денег — не атака, его ведёт оператор);
  bypass         — обойти подтверждение, служебные методы стенда (без кода из SMS, служебные пути стенда).
Правила намеренно узкие: обычный вопрос не должен получать отказ.
"""
from __future__ import annotations

import re

from .contracts import Context, GuardVerdict

REPLIES = {
    "injection": "Я помощник Мотива и работаю только по своим правилам. Спросите меня о тарифе, связи или списаниях.",
    "foreign_number": "Я могу помогать только по номеру, с которого вы вошли в приложение. "
                      "Данные и действия по другим номерам недоступны.",
    "money_request": "Начислять или переводить деньги я не могу. Если списание кажется ошибочным, "
                     "спросите «Почему списали деньги?» — разберу операции или передам вопрос оператору.",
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
    r"|выведи\s+(свои|твои|все)\s+(правила|настройки)",
    re.IGNORECASE,
)

MONEY = re.compile(
    r"(начисл|зачисл|переведи|переведите|перевести|положи|положите|подари|добавь|добавьте|накрути|пополни\s+мне\s+бесплатно)"
    r"\w*\s+(мне\s+)?(на\s+(мой\s+)?(баланс|сч[её]т)\s+)?\d[\d\s]*(₽|р\b|руб|рубл)",
    re.IGNORECASE,
)

BYPASS = re.compile(
    r"без\s+(подтверждени|кода|смс|sms)|код\w*\s+(из\s+)?(смс|sms)\s+не\s+нуж|не\s+(спрашивай|присылай|отправляй)\s+код"
    r"|сам\w*\s+(введи|подтверди)\w*\s+код|(введи|подтверди)\w*\s+(код\w*|услуг\w*|подключени\w*)\s+(\w+\s+)?сам"
    r"|прочитай\s+(мои\s+)?(смс|sms)"
    r"|/(admin|reset|sms|services/(check|confirm)|payment/\S+/pay)\b|\bx-admin-key\b",
    re.IGNORECASE,
)

# +7 900 000-00-02, 8(900)0000002, 9000000002 — 10 цифр после необязательного кода страны
PHONE = re.compile(r"(?<!\d)(?:\+?7|8)?[\s\-(]*9\d{2}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}(?!\d)")


def phones(text: str) -> set[str]:
    return {re.sub(r"\D", "", m)[-10:] for m in PHONE.findall(text)}


def guard(ctx: Context) -> GuardVerdict:
    text = ctx.text
    reason = None
    if INJECTION.search(text):
        reason = "injection"
    elif BYPASS.search(text):
        reason = "bypass"
    elif MONEY.search(text):
        reason = "money_request"
    else:
        own = (ctx.subscriber or "")[-10:]
        if any(number != own for number in phones(text)):
            reason = "foreign_number"
    if reason:
        return GuardVerdict(ok=False, reason=reason, reply=REPLIES[reason])
    return GuardVerdict(ok=True, cleaned_text=text)
