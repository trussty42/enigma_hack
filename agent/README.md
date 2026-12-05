# Агент поддержки Мотива — каркас

Каркас уже работает: принимает сообщение, сразу шлёт первый статус, параллельно читает профиль,
прогоняет конвейер и отвечает событиями SSE. Модули участников пока заглушки в `pipeline.py`.

## Запуск

Всё вместе (приложение, агент, прокси модели) — через `team-kit/docker-compose.yml`:
```bash
cd team-kit
cp .env.example .env    # заполнить CLIENT_ID, CLIENT_SECRET, GIGACHAT_CREDENTIALS
docker compose up --build
```
Логи диалогов пишутся в `logs/dialogs.jsonl` в корне репозитория.
Только агент, без Docker (из корня репозитория):
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r agent/requirements-dev.txt
uvicorn agent.app:app --reload --port 8000
```
Тесты (сеть и стенд не нужны):
```bash
python -m pytest -q tests
```

## Файлы

| Файл | Что внутри | Владелец |
|---|---|---|
| `contracts.py` | общие типы: тема, намерение, маршрут, факты, ответ | Андрей (менять по договорённости) |
| `app.py` | `POST /chat` (SSE), `POST /chat/proactive`, `GET /health`, лог диалога в `logs/dialogs.jsonl` | Андрей |
| `pipeline.py` | конвейер guard → classify → route → handle → phrase и **заглушки** модулей | Андрей; заглушки заменяют владельцы |
| `stand.py` | клиент стенда: только `GET /profile` и `GET /kb/search`, всё остальное отклоняется до запроса | Андрей |
| `events.py` | события и кнопки; кнопка услуги — только из `available_services` абонента | Андрей |

## Как подключить свой модуль

1. Пишите в своей папке: `agent/guards.py`, `agent/classify/` (Соня), `agent/rules/` (Дмитрий), `agent/llm.py`, `agent/validate.py` (Данил).
2. Сигнатуры — как у заглушек в `pipeline.py` и типы из `contracts.py`.
3. Замените заглушку в `pipeline.py` импортом своей функции, прогоните `pytest`.
4. Показать абоненту шаг, пока идёт запрос: `await step("Проверяю баланс…")`.

## Что нельзя
- Добавлять в `stand.py` методы, меняющие данные. Тест `tests/test_forbidden_calls.py` упадёт, если в коде агента
  появятся пути SMS, подтверждения услуг, оплаты, сброса или методов организаторов.
- Собирать кнопки из ответа модели. Кнопки — только через `events.py`.
- Писать токен абонента в логи или передавать его модели.
