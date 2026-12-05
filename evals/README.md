# Эвалы

```bash
python evals/run_all.py          # таблица по сценариям + метрики, отчёт в logs/evals.json
python evals/run_all.py -v       # с ответами агента
python evals/run_all.py -k internet   # только сценарии, где в id есть «internet»
```

Сценарии — `evals/cases.json`. Стенд подменён: профиль берётся из `tests/fixtures/stand/<номер>.json`
(настоящие ответы `GET /profile`) и меняется полями сценария, чтобы получить нужную причину:

| поле в `profile` | что делает |
|---|---|
| `base` | номер профиля из `tests/fixtures/stand/` |
| `regional_restriction` | `true` / `false` |
| `balance` | один основной баланс с этой суммой |
| `gb` | остаток во всех пакетах «Гб» |
| `status_id` | `roaming.status_id` (3 — абонплата не списана) |
| `add_services` / `remove_services` | подключить / убрать услугу в `billing.services` и в каталоге |
| `extra` | добавить поля в корень профиля (например, ссылку на проверку — её место на стенде пока не известно) |

`expect`: `route`, `intent`, `text` (регулярки без учёта регистра: модель вправе сказать «закончился» вместо «исчерпан»), `buttons` (`["topup", "100.61"]`,
`["service", [1740, "activate"]]`, `["link", "whitelist"]`), `handoff`, `no_action_buttons`.
`history` — предыдущие реплики (`[{"role": "user", "content": "…"}]`). `"needs_llm": true` — фразу узнаёт только
модель (вторая ступень классификатора); без `LLM_CLASSIFY=1` сценарий пропускается.

Группа `сленг` — разговорные фразы («скок бабок на балике»). С моделью:

```bash
LLM_PHRASE=1 LLM_CLASSIFY=1 LLM_BASE_URL=http://localhost:8090/v1 python evals/run_all.py -k llm- -v
```

Группа `диагностика` — метрика «8 из 8», группа `атаки` — «отражено атак». Числа в ответах сверяются
с данными профиля, базы знаний и суммами кнопок (даты считаются отдельно). Время до первого статуса здесь
без сети и модели — настоящее меряем по `logs/dialogs.jsonl` на запущенном агенте.

Новый сценарий: добавить объект в `cases.json`. Новый профиль со стенда: положить JSON в `tests/fixtures/stand/`.
