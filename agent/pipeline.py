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
from .rules.account import info_card, topup_advice
from .rules.roaming import KB_QUERY as ROAMING_KB_QUERY, roaming_answer
from .rules.charges import explain_charges
from .rules.services import classify_service, find_mentioned, service_action, service_info
from .rules import support
from .classify import VAGUE, norm
from .rules.internet import (APN_ADVICE, COOLING_HOW_Q, KB_QUERIES, InternetGuidance, add_guidance, cooling_help,
                             diagnose_internet)
from .stand import StandClient, StandError

log = logging.getLogger("agent.pipeline")

Step = Callable[[str], Awaitable[None]]   # await step("Проверяю баланс…") — показать шаг абоненту

FIRST_STATUS = "Смотрю ваш вопрос…"
# «Медленный интернет», когда по регламенту всё в норме (причина 8)
SLOW_ADVICE = ("По данным профиля ограничений не видно: пакет не исчерпан, баланс в порядке. Скорость зависит от "
               "покрытия в месте, где вы находитесь: перезагрузите телефон или включите и выключите авиарежим. "
               "Если не поможет — проверьте точку доступа (APN) в настройках мобильной сети.")
# В ответе «уточните вопрос» — только 3 подсказки: остальные темы — в меню частых вопросов у поля ввода (приложение)
CLARIFY_TOPICS = [
    ("Баланс и остатки", "Сколько у меня денег и гигабайт?"),
    ("Не работает интернет", "Не работает интернет"),
    ("Нет моего вопроса", "Нет моего вопроса"),
]
# Кнопка «Нет моего вопроса» и её синонимы: просим описать своими словами, оператор — под рукой
OTHER_QUESTION = {"нет моего вопроса", "нет нужного вопроса", "другой вопрос", "моего вопроса нет", "у меня другой вопрос"}


# «верните», «вернуть деньги», «возврат»; но не «вернулась из поездки»
REFUND = re.compile(r"\bверн(?:и|ите|уть|ете|ет|у)\b|\bвозврат\w*")

# «а за что?», «и сколько?», «не помогло», «всё равно не работает» — продолжение прошлого вопроса
FOLLOW_UP = re.compile(r"^(а|и|но|ну|тогда|еще|ещ[её])\b|не\s+помог\w*|не\s+получил\w*|вс[её]\s+равно|"
                       r"\bтоже\b|\bопять\b|\bснова\b|то\s+же\s+самое")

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
    """«Не помогло» после совета про APN. Модель могла переписать совет, поэтому ищем APN, а не точный текст."""
    last = ctx.history[-1].content.casefold() if ctx.history and ctx.history[-1].role == "assistant" else ""
    return (ctx.text.casefold().strip().rstrip(".!?") in {"не помогло", "всё равно не работает", "все равно не работает"}
            and ("apn" in last or "точк" in last))


def last_user(ctx: Context) -> str:
    return next((m.content for m in reversed(ctx.history) if m.role == "user"), "")


async def classify(ctx: Context, cleaned_text: str, step: Step | None = None,
                   meta: dict[str, Any] | None = None,
                   profile_task: "asyncio.Task[dict[str, Any]] | None" = None) -> Classification:
    """Кнопки чата (точный текст) → регулярки (agent/classify.py) → продолжение прошлого вопроса → модель."""
    text = cleaned_text.casefold().strip().rstrip(".!?")
    # Ответ на уточнение «что именно не работает» (кнопки после «нет связи»)
    last = ctx.history[-1].content if ctx.history and ctx.history[-1].role == "assistant" else ""
    if text in support.CALLS_OPTIONS and support.CALLS_ASK in last:
        return Classification(topic=Topic.MOTIV, intents=[Intent.NO_CONNECTION], confidence=1.0,
                              entities={"call_detail": support.CALLS_OPTIONS[text]})
    if text == COOLING_HOW_Q.casefold().rstrip("?"):   # кнопка «Пройти проверку» без ссылки на капчу
        return Classification(topic=Topic.MOTIV, intents=[Intent.INTERNET_DOWN], confidence=1.0,
                              entities={"cooling_help": True})
    if text in OTHER_QUESTION:
        return Classification(topic=Topic.MOTIV, intents=[Intent.OTHER], confidence=1.0, entities={"other_question": True})
    service = classify_service(text)
    if service:
        return service
    if text in ACCOUNT_QUESTIONS:
        return Classification(topic=Topic.MOTIV, intents=[ACCOUNT_QUESTIONS[text]], confidence=1.0)
    if text in {"не работает интернет", "не работает инет"} or after_apn(ctx):
        return Classification(topic=Topic.MOTIV, intents=[Intent.INTERNET_DOWN], confidence=1.0)
    # Свободный текст: ключевые слова (agent/classify.py). Услуги («подключи …») распознаны выше.
    cls = classify_text(cleaned_text)
    # «Оператор» второй раз подряд без сути — настаивает: передаём
    if cls.entities.get("vague") and re.search(r"оператор|специалист|человек|сотрудник", text) \
            and VAGUE.match(norm(last_user(ctx))):
        return Classification(topic=Topic.MOTIV, intents=[Intent.OTHER], confidence=0.9, entities={"operator": True})
    # Не узнали, но в вопросе названа услуга из каталога абонента («что такое мелодия вместо гудка»)
    if cls.topic in (Topic.UNCLEAR, Topic.OFFTOPIC) and not cls.entities.get("vague") and profile_task is not None:
        try:
            item = find_mentioned(await asyncio.shield(profile_task), cleaned_text)
        except Exception:  # noqa: BLE001 — профиль недоступен: идём дальше без каталога
            item = None
        if item:
            return Classification(topic=Topic.MOTIV, intents=[Intent.ENABLE_SERVICE], confidence=0.8,
                                  entities={"service_info": item["id"]})
    # Короткое продолжение («а за что 313?», «не помогло») — разбираем вместе с прошлым вопросом абонента
    if cls.topic in (Topic.UNCLEAR, Topic.OFFTOPIC) and not cls.entities.get("vague") and last_user(ctx) \
            and FOLLOW_UP.search(norm(cleaned_text)) and len(norm(cleaned_text).split()) <= 6:
        joined = classify_text(f"{last_user(ctx)}. {cleaned_text}")
        if joined.topic is Topic.MOTIV:
            joined.entities.pop("topup", None)
            return joined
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


# --- несколько вопросов в одном сообщении -----------------------------------
# «почему не работает интернет и сколько денег на счету?» — отвечаем на каждый вопрос по очереди (до трёх тем)
MAX_TOPICS = 3
MIN_WORDS_FOR_SPLIT = 8          # «почему списали за роуминг» — одна тема, а не две
FALLBACK_TEXT = "С этим вопросом лучше поможет оператор — передам ему ваш вопрос и данные номера."
# Какие строки карточки показать, если тема — не первая в ответе
CARD_ROWS = {Intent.CHECK_BALANCE: ("Баланс",), Intent.PACKAGE_LIMIT: ("Интернет", "Минуты", "Сообщения"),
             Intent.TARIFF_INFO: ("Тариф", "Абонплата"), Intent.CHARGE_DATE: ("Следующее списание", "Абонплата")}
# Уточнения, которые относятся к конкретной теме
TOPIC_ENTITIES = {Intent.CHECK_BALANCE: ("topup",), Intent.ENABLE_SERVICE: ("service_name",),
                  Intent.DISABLE_SERVICE: ("service_name",), Intent.DISPUTE_CHARGE: ("refund",),
                  Intent.NO_CONNECTION: ("call_detail",)}
SINGLE_ANSWER = ("other_question", "my_number", "service_info", "operator_topic", "operator")
# «уже третий раз пишу, никто не отвечает» — сначала извиниться
REPEATED = re.compile(r"\w+\s+раз\s+пиш|никто\s+не\s+отвеча|не\s+отвечает\s+никто|сколько\s+можно|не\s+достуч")
APOLOGY = "Извините, что пришлось ждать ответа."


def split_topics(ctx: Context, cls: Classification, rt: Route) -> bool:
    return (rt is Route.SOLVE and len(cls.intents) > 1 and cls.intents[0] is not Intent.ROAMING
            and not any(cls.entities.get(k) for k in SINGLE_ANSWER)
            and len(norm(ctx.text).split()) >= MIN_WORDS_FOR_SPLIT)


def topic_text(answer: Answer, intent: Intent) -> str:
    """Текст ответа по теме; карточка — короткой строкой с нужными полями."""
    text = answer.template_text or ""
    if answer.card:
        wanted = CARD_ROWS.get(intent)
        rows = [r for r in answer.card.get("rows") or []
                if (wanted is None or r.get("label") in wanted) and r.get("value") not in (None, "Нет данных")]
        if intent is Intent.CHECK_BALANCE:
            line = "; ".join(f"Сейчас на счёте {r['value']}" for r in rows)
        else:
            line = "; ".join(f"{r['label']}: {r['value']}" for r in rows)
        text = (line + "." if line else "") + (" " + text if text and line else text)
    return text


async def handle_topics(ctx: Context, cls: Classification, profile: dict[str, Any], step: Step,
                        stand: StandClient) -> Answer:
    """Ответ на каждую тему отдельным абзацем; кнопки и проверенные числа — из ответов по темам."""
    answers: list[tuple[Intent, Answer]] = []
    for intent in cls.intents[:MAX_TOPICS]:
        entities = {k: v for k, v in cls.entities.items() if k in TOPIC_ENTITIES.get(intent, ())}
        sub = Classification(topic=cls.topic, intents=[intent], confidence=cls.confidence, entities=entities,
                             stage=cls.stage)
        answers.append((intent, await handle_one(ctx, sub, Route.SOLVE, profile, step, stand)))
    main = answers[0][1]
    parts: list[str] = []
    buttons: list[dict[str, Any]] = []
    facts: dict[str, Any] = {}
    unanswered = False
    for n, (intent, answer) in enumerate(answers):
        facts.update(answer.facts_used)
        buttons += answer.buttons
        if n and answer.handoff:          # оператор по второй теме — кнопкой, а не сразу
            buttons.append(ev.handoff_button(answer.handoff.get("summary", ""), "Позвать оператора"))
        text = answer.template_text if n == 0 else topic_text(answer, intent)
        if text == FALLBACK_TEXT:
            unanswered = True
            continue
        so_far = "\n".join(parts)
        if n and answer.card and all(str(r.get("value")) in so_far for r in answer.card.get("rows") or []
                                     if r.get("label") in CARD_ROWS.get(intent, ())):
            continue                       # баланс уже назван в ответе про интернет
        if text:
            parts.append(text)
    if unanswered:
        parts.append("По остальному подскажет оператор — передам ему ваш вопрос и данные номера.")
        buttons.append(ev.handoff_button(support.summary(profile, ctx.text)))
    handoffs = [b for b in buttons if b.get("kind") == "handoff"]
    seen: set[tuple[str, str]] = set()
    unique = []
    for b in buttons:
        key = (str(b.get("kind")), str(b.get("label")))
        if b.get("kind") != "handoff" and key not in seen:
            seen.add(key)
            unique.append(b)
    if len(handoffs) == 1:
        unique.append(handoffs[0])
    elif handoffs:                     # одна кнопка оператора с резюме по всем темам
        unique.append(ev.handoff_button(support.summary(profile, ctx.text, *[h.get("summary", "") for h in handoffs])))
    return Answer(route=main.route, intent=main.intent, template_text="\n\n".join(parts), facts_used=facts,
                  card=main.card if not main.template_text else None, buttons=unique[:4], handoff=main.handoff)


async def handle(ctx: Context, cls: Classification, rt: Route, profile: dict[str, Any], step: Step, stand: StandClient) -> Answer:
    if split_topics(ctx, cls, rt):
        answer = await handle_topics(ctx, cls, profile, step, stand)
    else:
        answer = await handle_one(ctx, cls, rt, profile, step, stand)
    if rt is Route.SOLVE and REPEATED.search(norm(ctx.text)) and answer.template_text:
        answer.template_text = f"{APOLOGY} {answer.template_text}"
    return answer


async def handle_one(ctx: Context, cls: Classification, rt: Route, profile: dict[str, Any], step: Step, stand: StandClient) -> Answer:
    """Ответ по маршруту на одну тему (первую в cls.intents)."""
    if rt is Route.BOUNDARY:
        return Answer(route=rt, template_text="Я помогаю с услугами Мотива. Могу подсказать по тарифу, связи или списаниям.")
    if rt is Route.CLARIFY and cls.entities.get("vague") and re.search(r"оператор|специалист|человек|сотрудник",
                                                                       ctx.text.casefold()):
        return Answer(route=rt, template_text="Подскажите, с каким вопросом, — так оператор поможет быстрее. "
                                              "Или выберите тему:",
                      buttons=[ev.reply_button(label, text) for label, text in CLARIFY_TOPICS[:-1]]
                      + [ev.handoff_button(f"Абонент просит специалиста. Сообщение: {ctx.text[:300]}", "Позвать оператора")])
    if rt is Route.CLARIFY and cls.entities.get("thanks"):
        return Answer(route=rt, template_text="Пожалуйста! Если появится вопрос — напишите, помогу.")
    if rt is Route.CLARIFY:
        return Answer(
            route=rt,
            template_text="Подскажите, с чем помочь? Выберите тему или опишите вопрос своими словами.",
            buttons=[ev.reply_button(label, text) for label, text in CLARIFY_TOPICS],
        )
    intent = cls.intents[0] if cls.intents else Intent.OTHER
    if cls.entities.get("other_question") is True:
        return Answer(route=Route.CLARIFY, intent=intent,
                      template_text="Напишите вопрос своими словами — постараюсь помочь. Если не получится, передам его оператору.",
                      buttons=[ev.handoff_button("Абонент не нашёл свой вопрос в списке тем.", "Сразу к оператору")])
    if rt is Route.SOLVE and cls.entities.get("cooling_help") is True:
        return cooling_help()
    if rt is Route.SOLVE and cls.entities.get("my_number") is True:
        owner = profile.get("owner") if isinstance(profile.get("owner"), dict) else {}
        digits = re.sub(r"\D", "", str(owner.get("msisdn") or ctx.subscriber or ""))[-10:]
        if len(digits) == 10:
            number = f"+7 {digits[:3]} {digits[3:6]}-{digits[6:8]}-{digits[8:]}"
            return Answer(route=Route.CLARIFY, intent=intent, template_text=f"Ваш номер: {number}.")
    if rt is Route.SOLVE and cls.entities.get("service_info"):
        item = next((s for s in profile.get("available_services") or []
                     if isinstance(s, dict) and s.get("id") == cls.entities["service_info"]), None)
        if item:
            return service_info(profile, item)
    if cls.entities.get("operator_topic"):
        return support.operator_topic(profile, ctx.text, cls.entities["operator_topic"])
    if rt is Route.SOLVE and (intent is Intent.NO_CONNECTION or intent in support.HANDLERS):
        await step("Ищу ответ в базе знаний…")
        try:
            articles = await stand.kb_search(ctx.token, support.KB_QUERIES[intent])
        except StandError:
            articles = []
        if intent is Intent.NO_CONNECTION:
            question = last_user(ctx) if cls.entities.get("call_detail") else ctx.text
            return support.no_connection(profile, question or ctx.text, articles, cls.entities.get("call_detail"))
        return support.HANDLERS[intent](profile, ctx.text, articles)
    if rt is Route.SOLVE and intent is Intent.ROAMING:
        await step("Ищу условия роуминга в базе знаний…")
        try:
            articles = await stand.kb_search(ctx.token, ROAMING_KB_QUERY)
        except StandError:
            articles = []
        problem = any(i in cls.intents for i in (Intent.INTERNET_DOWN, Intent.SLOW_INTERNET, Intent.NO_CONNECTION))
        return roaming_answer(profile, articles, problem)
    if rt is Route.HANDOFF and cls.entities.get("operator") is True:
        return Answer(route=Route.HANDOFF, intent=intent, template_text="Передаю диалог оператору.",
                      handoff={"summary": support.summary(profile, ctx.text, "Абонент просит оператора"),
                               "question": ctx.text[:2000], "intent": intent.value, "checked": []})
    if rt is Route.SOLVE and intent in (Intent.ENABLE_SERVICE, Intent.DISABLE_SERVICE):
        return service_action(profile, intent, cls.entities.get("service_name", ""), ctx.text)
    if intent is Intent.DISPUTE_CHARGE and rt in (Route.SOLVE, Route.HANDOFF):
        return explain_charges(profile, ctx.text, refund=cls.entities.get("refund") is True)
    if rt is Route.SOLVE and intent is Intent.CHECK_BALANCE and cls.entities.get("topup") is True:
        answer = topup_advice(profile)
        if answer:
            return answer
    if rt is Route.SOLVE and intent in ACCOUNT_QUESTIONS.values():
        return info_card(profile, intent)
    if intent in (Intent.INTERNET_DOWN, Intent.SLOW_INTERNET) and rt is Route.SOLVE:
        await step("Проверяю остатки и списание абонплаты…")
        answer = diagnose_internet(profile)
        if intent is Intent.SLOW_INTERNET:
            answer.intent = intent
            if isinstance(answer, InternetGuidance) and answer.topic == "apn":
                answer.template_text = SLOW_ADVICE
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
                  template_text=FALLBACK_TEXT,
                  buttons=[ev.handoff_button(support.summary(profile, ctx.text))])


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
                if verdict.reason == "mass_action":   # намерение понятно, действие спорное
                    meta["intent"] = guards.mass_action_intent(ctx.text)
                # Спорное действие («отключи все услуги») — к оператору по кнопке (кейс, «Опасное действие»)
                buttons = [ev.handoff_button(f"Абонент просит массовое действие с услугами: {ctx.text[:300]}")] \
                    if verdict.reason == "mass_action" else None
                await queue.put(ev.message(verdict.reply or "С этим я помочь не могу. Спросите меня о тарифе, связи или списаниях.",
                                           buttons))
                return

            cls = await classify(ctx, verdict.cleaned_text or ctx.text, step, meta, profile_task)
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
