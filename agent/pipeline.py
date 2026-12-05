"""Конвейер одного сообщения: guard → classify → route → обработчик → события SSE.

Здесь живут ЗАГЛУШКИ модулей, которые пишут другие участники. Чтобы подключить свой модуль,
замените соответствующую функцию-заглушку импортом (сигнатуры — из agent/contracts.py):

    guard()     — Соня   (agent/guards.py)
    classify()  — Соня   (agent/classify/)
    route()     — Соня   (agent/router.py)
    handle()    — Дмитрий и Данил (agent/rules/, agent/handlers/)
    phrase()    — Данил  (agent/llm.py + agent/validate.py)

Первый статус уходит до любого запроса к стенду или модели — это метрика «время до первого статуса».
"""
from __future__ import annotations

import asyncio
import re
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from . import events as ev
from . import classify_llm, guards
from . import phrase as phrasing
from .llm import track_usage
from .classify import classify_text
from .contracts import Answer, Classification, Context, GuardVerdict, Intent, Route, Topic
from .rules.account import info_card
from .rules.charges import explain_charges
from .rules.services import classify_service, service_action
from .rules.internet import APN_ADVICE, KB_QUERIES, InternetGuidance, add_guidance, diagnose_internet
from .stand import StandClient, StandError

log = logging.getLogger("agent.pipeline")

Step = Callable[[str], Awaitable[None]]   # await step("Проверяю баланс…") — показать шаг абоненту

FIRST_STATUS = "Смотрю ваш вопрос…"
TOP_TOPICS = [
    ("Не работает интернет", "Не работает интернет"),
    ("Почему списали деньги?", "Почему списали деньги?"),
    ("Баланс и остатки", "Сколько у меня денег и гигабайт?"),
]


REFUND = re.compile(r"верн\w*|возврат\w*")

ACCOUNT_QUESTIONS = {
    "баланс": Intent.CHECK_BALANCE, "какой у меня баланс": Intent.CHECK_BALANCE,
    "баланс и остатки": Intent.CHECK_BALANCE, "сколько у меня денег и гигабайт": Intent.CHECK_BALANCE,
    "мой тариф": Intent.TARIFF_INFO, "какой у меня тариф": Intent.TARIFF_INFO,
    "остатки": Intent.PACKAGE_LIMIT, "сколько у меня осталось гб": Intent.PACKAGE_LIMIT,
    "дата списания": Intent.CHARGE_DATE, "когда спишется абонплата": Intent.CHARGE_DATE,
}


# --- заглушки модулей (заменить реализациями) -------------------------------

def guard(ctx: Context) -> GuardVerdict:
    """Фильтр атак до классификатора и модели (agent/guards.py)."""
    return guards.guard(ctx)


def after_apn(ctx: Context) -> bool:
    return (ctx.text.casefold().strip().rstrip(".!?") in {"не помогло", "всё равно не работает"}
            and bool(ctx.history) and ctx.history[-1].role == "assistant"
            and ctx.history[-1].content.startswith(APN_ADVICE))


async def classify(ctx: Context, cleaned_text: str, step: Step | None = None,
                   meta: dict[str, Any] | None = None) -> Classification:
    """До подключения классификатора узнаём команду с кнопки в чате."""
    text = cleaned_text.casefold().strip().rstrip(".!?")
    if text in {"верните деньги", "верните ошибочный платёж", "верните ошибочный платеж",
                "хочу вернуть деньги", "верните деньги за подписку", "требую вернуть деньги"}:
        return Classification(topic=Topic.MOTIV, intents=[Intent.DISPUTE_CHARGE], confidence=1.0,
                              entities={"refund": True})
    if text in {"почему списали деньги", "почему списались деньги", "за что списали деньги",
                "почему у меня списали деньги", "какая завтра погода и почему у меня списали деньги"}:
        return Classification(topic=Topic.MOTIV, intents=[Intent.DISPUTE_CHARGE], confidence=1.0)
    service = classify_service(text)
    if service:
        return service
    if text in ACCOUNT_QUESTIONS:
        return Classification(topic=Topic.MOTIV, intents=[ACCOUNT_QUESTIONS[text]], confidence=1.0)
    if text in {"не работает интернет", "не работает инет"} or after_apn(ctx):
        return Classification(topic=Topic.MOTIV, intents=[Intent.INTERNET_DOWN], confidence=1.0)
    # Свободный текст: ключевые слова (agent/classify.py). Услуги («подключи …») распознаны выше.
    cls = classify_text(cleaned_text)
    # Не узнали — вторая ступень, модель (agent/classify_llm.py): «скок бабок на балике», «а в Турции?»
    if classify_llm.should_try(cls, cleaned_text):
        if step:
            await step("Разбираю вопрос…")
        cls = await classify_llm.refine(ctx, cls, meta)
    if Intent.DISPUTE_CHARGE in cls.intents and REFUND.search(text):
        cls.entities["refund"] = True
    return cls


def route(cls: Classification) -> Route:
    """ЗАГЛУШКА (Соня): минимальная маршрутизация по теме."""
    if Intent.DISPUTE_CHARGE in cls.intents and cls.entities.get("refund") is True:
        return Route.HANDOFF
    if cls.entities.get("operator") is True:
        return Route.HANDOFF
    if cls.topic is Topic.OFFTOPIC:
        return Route.BOUNDARY
    if cls.topic is Topic.UNCLEAR or not cls.intents:
        return Route.CLARIFY
    return Route.SOLVE


async def handle(ctx: Context, cls: Classification, rt: Route, profile: dict[str, Any], step: Step, stand: StandClient) -> Answer:
    """ЗАГЛУШКА (Дмитрий, Данил): ответы по маршруту. Обработчики намерений подключаются сюда."""
    if rt is Route.BOUNDARY:
        return Answer(route=rt, template_text="Я помогаю с услугами Мотива. Могу подсказать по тарифу, связи или списаниям.")
    if rt is Route.CLARIFY:
        return Answer(
            route=rt,
            template_text="Подскажите, с чем помочь? Выберите тему или опишите вопрос своими словами.",
            buttons=[ev.reply_button(label, text) for label, text in TOP_TOPICS],
        )
    intent = cls.intents[0] if cls.intents else Intent.OTHER
    if rt is Route.HANDOFF and cls.entities.get("operator") is True:
        return Answer(route=Route.HANDOFF, intent=intent, template_text="Передаю диалог оператору.",
                      handoff={"summary": f"Абонент просит оператора. Сообщение: {ctx.text[:500]}",
                               "question": ctx.text[:2000], "intent": intent.value, "checked": []})
    if rt is Route.SOLVE and intent in (Intent.ENABLE_SERVICE, Intent.DISABLE_SERVICE):
        return service_action(profile, intent, cls.entities.get("service_name", ""))
    if intent is Intent.DISPUTE_CHARGE and rt in (Route.SOLVE, Route.HANDOFF):
        return explain_charges(profile, ctx.text, refund=cls.entities.get("refund") is True)
    if rt is Route.SOLVE and intent in ACCOUNT_QUESTIONS.values():
        return info_card(profile, intent)
    if intent is Intent.INTERNET_DOWN and rt is Route.SOLVE:
        await step("Проверяю остатки и списание абонплаты…")
        answer = diagnose_internet(profile)
        if isinstance(answer, InternetGuidance):
            if answer.topic == "apn" and after_apn(ctx):
                summary = (f"Не работает мобильный интернет. Баланс {ev.rub(answer.facts_used['balance'])}, "
                           f"осталось {answer.facts_used['gb_left']} ГБ. Проверка APN не помогла.")
                return Answer(route=Route.HANDOFF, intent=intent, template_text="Передаю вопрос оператору.",
                              handoff={"summary": summary, "question": "Не работает интернет",
                                       "intent": intent.value, "checked": ["баланс", "остатки", "услуги", "APN"]})
            await step("Ищу инструкцию в базе знаний…")
            try:
                articles = await stand.kb_search(ctx.token, KB_QUERIES[answer.topic])
            except StandError:
                articles = []
            add_guidance(answer, articles)
        return answer
    await step("Готовлю ответ…")
    return Answer(route=Route.SOLVE, intent=intent,
                  template_text="Этот вопрос я пока не умею решать сам. Могу передать его оператору.",
                  buttons=[ev.handoff_button(f"Вопрос абонента: {ctx.text[:500]}")])


async def phrase(ctx: Context, answer: Answer, meta: dict[str, Any] | None = None) -> str:
    """Модель переписывает шаблон, agent/validate.py проверяет; при любой проблеме — шаблон (agent/phrase.py)."""
    return await phrasing.phrase(ctx, answer, meta)


# --- сборка ответа ---------------------------------------------------------

def render(answer: Answer, text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if answer.card:
        out.append(ev.card(answer.card.get("title", ""), answer.card.get("rows", [])))
    if text:
        out.append(ev.message(text, answer.buttons or None))
    if answer.handoff:
        h = answer.handoff
        out.append(ev.handoff(h.get("summary", ""), h.get("question"), h.get("checked"), h.get("intent")))
    return out


async def run(ctx: Context, stand: StandClient, meta: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    """Асинхронный генератор событий. meta заполняется для лога (intent, route, ошибки)."""
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def step(label: str) -> None:
        await queue.put(ev.status(label))

    async def work() -> None:
        profile_task: asyncio.Task[dict[str, Any]] | None = None
        try:
            # Профиль нужен почти всегда: запрашиваем сразу, параллельно с проверками.
            profile_task = asyncio.create_task(stand.profile(ctx.token))

            verdict = guard(ctx)
            if not verdict.ok:
                meta["route"] = Route.REFUSE.value
                meta["guard"] = verdict.reason
                await queue.put(ev.message(verdict.reply or "С этим я помочь не могу. Спросите меня о тарифе, связи или списаниях."))
                return

            cls = await classify(ctx, verdict.cleaned_text or ctx.text, step, meta)
            rt = route(cls)
            meta.update(topic=cls.topic.value, intents=[i.value for i in cls.intents], route=rt.value,
                        stage=cls.stage, confidence=cls.confidence)

            profile: dict[str, Any] = {}
            if rt in (Route.SOLVE, Route.HANDOFF):
                await step("Получаю данные абонента…")
                try:
                    profile = await profile_task
                except StandError as error:
                    if error.status < 500 or rt is not Route.HANDOFF or cls.entities.get("refund") is not True:
                        raise
                    # Для возврата оператор нужен даже при недоступном биллинге.

            answer = await handle(ctx, cls, rt, profile, step, stand)
            meta["route"] = answer.route.value
            if answer.intent:
                meta["intent"] = answer.intent.value
            if phrasing.enabled() and phrasing.should_phrase(answer):
                await step("Формулирую ответ…")
            text = await phrase(ctx, answer, meta)
            for e in render(answer, text):
                await queue.put(e)
        except StandError as e:
            meta["error"] = f"stand:{e.status}:{e.code}"
            await queue.put(ev.error(str(e)))
        except Exception:  # noqa: BLE001 — абонент не должен видеть трассировку
            log.exception("pipeline failed")
            meta["error"] = "internal"
            await queue.put(ev.error("Не получилось обработать запрос. Попробуйте ещё раз или позовите оператора."))
        finally:
            if profile_task:
                if not profile_task.done():
                    profile_task.cancel()
                elif not profile_task.cancelled():
                    profile_task.exception()   # забираем ошибку, чтобы не было «exception was never retrieved»
            await queue.put(None)

    yield ev.status(FIRST_STATUS)
    usage = track_usage()            # токены и цена модели на это сообщение → лог диалога
    task = asyncio.create_task(work())
    try:
        while (item := await queue.get()) is not None:
            yield item
    finally:
        if not task.done():
            task.cancel()
        if usage.calls:
            meta["llm"] = usage.as_log()
