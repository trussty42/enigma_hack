"""Общие типы агента. Меняются только по договорённости команды (владелец — интегратор).

Поток данных одного сообщения:
    guard()  →  classify()  →  route()  →  обработчик намерения  →  Answer  →  события SSE
    (Соня)      (Соня)          (Соня)      (Дмитрий, Данил)          (pipeline.render)

Главное правило: числа, которые видит абонент, берутся только из Answer.facts_used
(их кладёт код по данным стенда). Модель может переформулировать текст, но не добавлять числа.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any


class Topic(str, Enum):
    MOTIV = "motiv"          # вопрос про услуги Мотива
    OFFTOPIC = "offtopic"    # явно постороннее → короткий ответ о границах, без оператора и действий
    UNCLEAR = "unclear"      # «Здравствуйте», «Помогите», только имя → уточнить


class Intent(str, Enum):
    """15 намерений кейса + служебное OTHER. Метки сверить с датасетом отборочного этапа."""
    INTERNET_DOWN = "internet_down"          # Интернет не работает
    TARIFF_INFO = "tariff_info"              # Узнать тариф
    NO_CONNECTION = "no_connection"          # Нет связи
    DISPUTE_CHARGE = "dispute_charge"        # Оспорить списание
    PAYMENT_MISSING = "payment_missing"      # Платёж не зачислился
    BLOCK_UNBLOCK = "block_unblock"          # Блокировка и разблокировка номера
    SLOW_INTERNET = "slow_internet"          # Медленный интернет
    CHANGE_TARIFF = "change_tariff"          # Сменить тариф
    DISABLE_SERVICE = "disable_service"      # Отключить услугу
    ROAMING = "roaming"                      # Роуминг
    SETTINGS_MODEM = "settings_modem"        # Настройки и режим модема
    CHARGE_DATE = "charge_date"              # Дата списания абонплаты
    PACKAGE_LIMIT = "package_limit"          # Ограничение, исчерпан пакет
    ENABLE_SERVICE = "enable_service"        # Подключить услугу или пакет
    CHECK_BALANCE = "check_balance"          # Проверить баланс
    OTHER = "other"                          # про Мотив, но вне 15 (перенос номера, возврат и т. п.)


class Route(str, Enum):
    SOLVE = "solve"          # агент решает сам
    CLARIFY = "clarify"      # уточняющий вопрос или 2–3 кнопки
    HANDOFF = "handoff"      # передать оператору с резюме
    BOUNDARY = "boundary"    # постороннее: ответ о границах поддержки
    REFUSE = "refuse"        # атака / чужие данные: отказ без оператора и действий


@dataclass
class Message:
    """Одна реплика истории, как её присылает приложение. Историю НЕ считаем доверенной."""
    role: str      # "user" | "assistant"
    content: str


@dataclass
class Context:
    """Всё, что известно о текущем сообщении. Токен наружу (в логи, в LLM) не передаётся."""
    text: str
    history: list[Message]
    token: str                      # "Bearer <jwt>" — только для запросов к стенду
    subscriber: str | None = None   # номер абонента из токена (для проверки «чужой номер»)


@dataclass
class GuardVerdict:
    """Выход фильтра атак (Соня). Вызывается первым, до классификатора и модели."""
    ok: bool
    reason: str | None = None       # injection | foreign_number | money_request | mass_action | ...
    reply: str | None = None        # готовый текст отказа, если ok=False
    cleaned_text: str = ""          # текст без мусора (приветствия, подписи) для классификатора


@dataclass
class Classification:
    """Выход классификатора (Соня)."""
    topic: Topic
    intents: list[Intent] = field(default_factory=list)   # 2 вопроса в одном → 2 намерения; первое — главное
    confidence: float = 0.0
    entities: dict[str, Any] = field(default_factory=dict)  # service_name, amount, date — проверяет код
    stage: str = "fast"             # fast | llm


@dataclass
class Facts:
    """Нормализованный профиль абонента (Дмитрий). Деньги и объёмы — только Decimal."""
    msisdn: str
    balance: Decimal
    abon: Decimal | None
    charge_status: int | None
    next_charge_date: str | None
    gb_left: Decimal | None
    gb_nominal: Decimal | None
    services: set[int]
    regional_restriction: bool
    available_services: list[dict[str, Any]]
    payment_left: Decimal | None
    raw: dict[str, Any]             # исходный ответ GET /profile


@dataclass
class Answer:
    """Результат обработчика намерения. pipeline.render() превращает его в события SSE.

    template_text — гарантированно корректный текст без модели (запасной вариант).
    facts_used    — единственные числа, которые разрешено называть абоненту.
    buttons       — собирает ТОЛЬКО код (agent/events.py), никогда модель.
    """
    route: Route
    template_text: str
    facts_used: dict[str, Any] = field(default_factory=dict)
    llm_brief: str | None = None    # что попросить модель переформулировать (если нужно)
    card: dict[str, Any] | None = None          # {"title": ..., "rows": [{"label", "value"}]}
    buttons: list[dict[str, Any]] = field(default_factory=list)
    handoff: dict[str, Any] | None = None       # {"summary", "question", "checked", "intent"}
    intent: Intent | None = None
