"""Роуминг: подключена ли услуга (из профиля), условия — из базы знаний стенда, кнопка — из каталога абонента.

Цены по странам агент не придумывает: если в базе знаний нет статьи про роуминг, честно предлагаем оператора.
Услугу ищем по названию («Роуминг»), а не по номеру: у скрытых абонентов каталог может отличаться.
"""
from __future__ import annotations

from typing import Any

from agent import events
from agent.contracts import Answer, Intent, Route
from agent.rules.kb import snippet

KB_QUERY = "роуминг связь и интернет за границей"


def _is_roaming(name: Any) -> bool:
    return isinstance(name, str) and "роуминг" in name.casefold()


def roaming_status(profile: dict) -> bool | None:
    """True — услуга «Роуминг» подключена, False — нет или заблокирована, None — по профилю не понять."""
    services = ((profile.get("billing") or {}).get("services") or {})
    items = [s for key in ("service", "ownTariffService") for s in services.get(key) or [] if isinstance(s, dict)]
    found = [s for s in items if _is_roaming(s.get("fullName")) or _is_roaming(s.get("name"))]
    if not items:
        return None
    if not found:
        return False
    return any(s.get("is_blocked") in (False, 0, "0") for s in found)


def roaming_answer(profile: dict, articles: list[dict], problem: bool = False) -> Answer:
    """problem — абонент жалуется на связь за границей («в Турции не работает интернет»)."""
    status = roaming_status(profile)
    catalog = [s for s in profile.get("available_services") or [] if isinstance(s, dict) and _is_roaming(s.get("name"))]
    buttons: list[dict[str, Any]] = []
    if status is True and problem:
        text = "Услуга «Роуминг» у вас подключена — дело не в ней. Проверьте, что включена передача данных в роуминге."
        buttons.append(events.handoff_button("Абонент за границей, связь не работает. Услуга «Роуминг» подключена.",
                                             "Не помогло — к оператору"))
        return Answer(route=Route.SOLVE, intent=Intent.ROAMING, template_text=text, buttons=buttons)
    if status is True:
        text = "Услуга «Роуминг» у вас подключена."
        for s in catalog:
            if s.get("can_deactivate"):
                buttons.append(events.service_button("Отключить роуминг", s["id"], "deactivate", catalog))
                break
    elif status is False:
        text = "Услуга «Роуминг» у вас не подключена — подключите её до поездки."
        for s in catalog:
            if s.get("can_activate"):
                buttons.append(events.service_button("Подключить роуминг", s["id"], "activate", catalog))
                break
    else:
        text = "По данным профиля не удалось понять, подключён ли роуминг."
    kb = snippet(articles, ("роуминг",))
    if kb:
        text += "\n" + kb
    else:
        text += " Условия и цены в конкретной стране подскажет оператор."
        buttons.append(events.handoff_button("Абонент спрашивает об условиях роуминга. "
                                             f"Роуминг: {'подключён' if status else 'не подключён' if status is False else 'неизвестно'}.",
                                             "Узнать условия у оператора"))
    return Answer(route=Route.SOLVE, intent=Intent.ROAMING, template_text=text, buttons=buttons)

