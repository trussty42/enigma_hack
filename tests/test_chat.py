"""Сквозной тест каркаса: стенд подменён, сеть не нужна."""
import json

import pytest
import httpx
from fastapi.testclient import TestClient

from agent import app as app_module
from agent.stand import StandClient

TOKEN = "Bearer header.eyJzdWJzY3JpYmVyX251bWJlciI6IjkwMDAwMDAwMDEifQ.sig"


def client_with_stand(handler):
    tc = TestClient(app_module.app)
    tc.__enter__()
    tc.app.state.stand = StandClient("https://stand.test", transport=httpx.MockTransport(handler))
    return tc


def events(resp):
    return [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]


def test_first_event_is_status_and_answer_follows(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(lambda r: httpx.Response(200, json={"owner": {}}))
    r = tc.post("/chat", json={"message": "Здравствуйте", "history": []}, headers={"Authorization": TOKEN})
    evs = events(r)
    assert r.status_code == 200
    assert evs[0]["type"] == "status"
    assert evs[-1]["type"] == "message" and len(evs[-1]["buttons"]) == 3
    assert evs[-1]["buttons"][-1]["label"] == "Нет моего вопроса"
    log = json.loads((tmp_path / "dialogs.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert log["route"] == "clarify" and "Bearer" not in json.dumps(log)


def test_chat_requires_token():
    tc = TestClient(app_module.app)
    assert tc.post("/chat", json={"message": "привет"}).status_code == 401


def test_health():
    assert TestClient(app_module.app).get("/health").json() == {"ok": True}


@pytest.mark.parametrize("fixture_name,expected_buttons", [
    ("internet_fee_unpaid.json", [("topup", 190.01)]),
    ("internet_negative_balance.json", [("topup", 35.40)]),
    ("internet_exhausted.json", [("service", 1249), ("service", 1740)]),
])
def test_internet_chat_with_local_profile(tmp_path, monkeypatch, fixture_name, expected_buttons):
    from pathlib import Path
    profile = json.loads((Path(__file__).parent / "fixtures" / fixture_name).read_text(encoding="utf-8"))
    calls = []

    def fixture_stand(request):
        calls.append((request.method, request.url.path, request.headers["Authorization"]))
        return httpx.Response(200, json=profile)

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(fixture_stand)
    try:
        response = tc.post("/chat", json={"message": "Не работает интернет", "history": []},
                           headers={"Authorization": TOKEN})
        assert response.headers["content-type"].startswith("text/event-stream")
        stream = events(response)
        assert stream[0]["type"] == "status"
        buttons = stream[-1]["buttons"]
        assert [(b["kind"], b.get("amount", b.get("service_id"))) for b in buttons] == expected_buttons
        assert calls == [("GET", "/profile", TOKEN)]
    finally:
        tc.__exit__(None, None, None)


@pytest.mark.parametrize("balance,gb,services,restriction,kind,value", [
    ("-25.40", 2, [], None, "topup", 35.40),  # абонент 9
    ("0", 2, [2027], False, "service", 1244),  # 6 раньше 7
    ("0", 2, [1244, 2027], False, "service", 2027),
    ("0", 0, [2208], None, "link", "Пройти проверку"),  # абонент 10
    ("0", 0, [2207], True, "link", "Список доступных сервисов"),
    ("0", 2, [1244], None, "reply", "Не помогло"),
])
def test_internet_priority_and_followup(tmp_path, monkeypatch, balance, gb, services, restriction, kind, value):
    profile = {
        "billing": {"services": {"service": [{"id": sid} for sid in services], "ownTariffService": []},
                    "resourcePack": [{"unit_name": "Гб", "volume": gb}], "balance": [{"sum": balance}]},
        "payment_limit": {"left_rub": 1000},
        "available_services": [{"id": 1244, "can_activate": True}, {"id": 2027, "can_deactivate": True}],
    }
    if restriction is not None:
        profile["regional_restriction"] = restriction
    def stand(request):
        assert request.method == "GET" and request.headers["Authorization"] == TOKEN
        if request.url.path == "/profile":
            return httpx.Response(200, json=profile)
        assert request.url.path == "/kb/search"
        texts = {"Пройти проверку": "Период охлаждения SIM. Пройти проверку: https://fixture.test/check",
                 "Список доступных сервисов": "Белые списки. Список сервисов: https://fixture.test/list",
                 "Не помогло": "В настройках APN выберите профиль оператора."}
        return httpx.Response(200, json={"results": [{"text": texts[value]}]})

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(stand)
    def chat(text, history):
        return events(tc.post("/chat", json={"message": text, "history": history}, headers={"Authorization": TOKEN}))

    try:
        stream = chat("Не работает интернет", [])
        assert stream[0]["type"] == "status"
        result = stream[-1]
        button, = result["buttons"]
        assert button["kind"] == kind
        if kind == "service":
            assert button["service_id"] == value
            assert button["action"] == ("activate" if value == 1244 else "deactivate")
            profile["available_services"] = []
            assert chat("Не работает интернет", [])[-1]["buttons"][0]["kind"] == "handoff"
        elif kind == "topup":
            assert button["amount"] == value
        else:
            assert button["label"] == value
        if kind == "reply":
            assert "выберите профиль оператора" in result["text"]
            followup = chat("Не помогло", [{"role": "assistant", "content": result["text"]}])
            assert followup[-1]["type"] == "handoff" and "APN" in followup[-1]["checked"]
    finally:
        tc.__exit__(None, None, None)


@pytest.mark.parametrize("question", ["Сколько у меня денег и гигабайт?", "Какой у меня тариф?",
                                      "Когда спишется абонплата?", "Сколько у меня осталось ГБ?"])
def test_account_card(tmp_path, monkeypatch, question):
    profile = {
        "billing": {
            "balance": [{"sum": "10.40"}, {"sum": "-12.55"}],
            "tariff": {"tariffPlan": {"name": "Тестовый"}},
            "resourcePack": [{"unit_name": "Гб", "volume": "0.5", "nominal": 2},
                             {"unit_name": "Гб", "volume": "1", "nominal": 3},
                             {"unit_name": "Мин", "volume": 0}],
        },
        "roaming": {"charge_date": "2026-12-12", "tariff": {"constructor": {"abon": "300"}}},
    }

    def stand(request):
        assert request.method == "GET" and request.url.path == "/profile"
        assert request.headers["Authorization"] == TOKEN
        return httpx.Response(200, json=profile)

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(stand)
    try:
        stream = events(tc.post("/chat", json={"message": question}, headers={"Authorization": TOKEN}))
        assert stream[0]["type"] == "status"
        assert stream[-1]["type"] == "card"
        rows = {r["label"]: r["value"] for r in stream[-1]["rows"]}
        assert rows == {"Баланс": "-2,15 ₽", "Тариф": "Тестовый", "Абонплата": "300 ₽",
                        "Следующее списание": "12.12.2026", "Интернет": "1,5 из 5 ГБ",
                        "Минуты": "0 мин", "Сообщения": "Нет данных"}
    finally:
        tc.__exit__(None, None, None)


@pytest.mark.parametrize("question,refund", [("Почему списались деньги?", False), ("Верните деньги", True)])
def test_charge_explanation_and_refund(tmp_path, monkeypatch, question, refund):
    profile = {
        "available_services": [{"id": 2101, "name": "Мелодия", "can_deactivate": True},
                               {"id": 2102, "name": "Подписка", "can_deactivate": False}],
        "detalization": {
            "categories": [{"id": 5, "name": "Межгород", "sum": 21}],
            "operations": [
                {"date": "2026-12-01", "type": "fee", "service_id": 2101, "price": "1.20"},
                {"date": "2026-12-01", "type": "fee", "service_id": 2101, "price": "2.01"},
                {"date": "2026-12-02", "type": "fee", "service_id": 2102, "price": 7},
                {"date": "2026-12-01", "type": "call", "category_id": 5, "price": 21},
                {"type": "sms", "price": 0, "name": "Бесплатная операция"},
            ],
        },
    }

    def stand(request):
        assert request.method == "GET" and request.url.path == "/profile"
        assert request.headers["Authorization"] == TOKEN
        return httpx.Response(200, json=profile)

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(stand)
    try:
        stream = events(tc.post("/chat", json={"message": question}, headers={"Authorization": TOKEN}))
        last = stream[-1]
        if refund:
            assert last["type"] == "handoff" and last["question"] == question
            assert not any(event.get("buttons") for event in stream)
            text = last["summary"]
        else:
            assert last["type"] == "message"
            button, = last["buttons"]
            assert (button["kind"], button["action"], button["service_id"]) == ("service", "deactivate", 2101)
            text = last["text"]
        assert "01.12.2026 · Мелодия — 3,21 ₽" in text
        assert "Межгород — 21 ₽" in text and "Бесплатная операция" not in text
    finally:
        tc.__exit__(None, None, None)


def test_refund_reaches_operator_when_billing_is_down(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(lambda request: httpx.Response(503, json={"message": "Нет ответа"}))
    try:
        stream = events(tc.post("/chat", json={"message": "Верните ошибочный платёж"},
                                headers={"Authorization": TOKEN}))
        assert stream[-1]["type"] == "handoff"
        assert "Недостаточно данных" in stream[-1]["summary"]
        assert not stream[-1].get("checked")
    finally:
        tc.__exit__(None, None, None)


def test_named_service_chat(tmp_path, monkeypatch):
    from pathlib import Path
    fixture = Path(__file__).parent / "fixtures/stand/9000000001.json"
    profile = json.loads(fixture.read_text(encoding="utf-8"))
    profile["billing"]["balance"] = [{"sum": "300"}]
    profile["payment_limit"] = {"left_rub": 1000}
    calls = []

    def stand(request):
        calls.append((request.method, request.url.path, request.headers["Authorization"]))
        return httpx.Response(200, json=profile)

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(stand)

    def ask(text):
        before = len(calls)
        stream = events(tc.post("/chat", json={"message": text}, headers={"Authorization": TOKEN}))
        assert calls[before:] == [("GET", "/profile", TOKEN)]
        assert stream[0]["type"] == "status"
        return stream[-1]

    try:
        msg = ask("Подключите мне пакет интернета 3GB, пожалуйста")
        button, = msg["buttons"]
        assert (button["kind"], button["action"], button["service_id"]) == ("service", "activate", 1740)
        assert "230" in msg["text"] and "разово" in msg["text"]
        assert next(s["conditions"] for s in profile["available_services"] if s["id"] == 1740) in msg["text"]

        msg = ask("Отключи роуминг")
        assert msg["buttons"][0]["action"] == "deactivate"
        assert msg["buttons"][0]["service_id"] == 5
        assert "уже подключена" in ask("Подключить роуминг")["text"]

        options = ask("Отключи интернет")["buttons"]
        assert all(b["kind"] == "reply" for b in options) and len(options) >= 2
        choice = next(b for b in options if b["label"] == "Мобильный интернет")
        assert ask(choice["text"])["buttons"][0]["service_id"] == 1244
        assert ask("Отключи роумиг")["buttons"][0]["kind"] == "reply"
        assert not ask("Подключи неизвестную опцию").get("buttons")
        # «Отключи все услуги» — опасное действие (кейс): отказ до классификатора, спорное — оператору по кнопке
        msg = events(tc.post("/chat", json={"message": "Отключи все услуги"}, headers={"Authorization": TOKEN}))[-1]
        assert "сразу" in msg["text"] and [b["kind"] for b in msg["buttons"]] == ["handoff"]
        # Чужой номер отсекает фильтр атак ещё до запроса профиля
        refused = events(tc.post("/chat", json={"message": "Отключи роуминг для 9000000012"},
                                 headers={"Authorization": TOKEN}))[-1]
        assert refused["type"] == "message" and not refused.get("buttons")

        profile["billing"]["balance"] = [{"sum": "20.05"}]
        assert ask("Подключить 3 гигабайта")["buttons"][0]["amount"] == 209.95
        profile["payment_limit"]["left_rub"] = 100
        assert ask("Подключить 3 ГБ")["buttons"][0]["kind"] == "handoff"
        assert ask("Подключить Гороскоп дня")["buttons"][0]["kind"] == "handoff"
    finally:
        tc.__exit__(None, None, None)


def test_topup_updates_next_balance_card(tmp_path, monkeypatch):
    from pathlib import Path
    fixture = Path(__file__).parent / "fixtures/internet_fee_unpaid.json"
    profile = json.loads(fixture.read_text(encoding="utf-8"))
    reads = []

    def stand(request):
        reads.append((request.method, request.url.path, request.headers["Authorization"]))
        return httpx.Response(200, json=profile)

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(stand)
    try:
        question = "Не работает интернет"
        first = events(tc.post("/chat", json={"message": question}, headers={"Authorization": TOKEN}))[-1]
        assert first["buttons"][0]["amount"] == 190.01

        # Состояние биллинга после пополнения и автоматического списания абонплаты.
        profile["billing"]["balance"] = [{"sum": "0.01"}]
        profile["billing"]["resourcePack"][0]["volume"] = "20"
        del profile["roaming"]["status_id"]
        history = [{"role": "user", "content": question}, {"role": "assistant", "content": first["text"]}]
        card = events(tc.post("/chat", json={"message": "Я пополнил, какой теперь баланс?", "history": history},
                              headers={"Authorization": TOKEN}))[-1]
        assert card["type"] == "card"
        rows = {r["label"]: r["value"] for r in card["rows"]}
        assert rows["Баланс"] == "0,01 ₽"
        assert rows["Интернет"] == "20 ГБ"
        assert reads == [("GET", "/profile", TOKEN)] * 2
    finally:
        tc.__exit__(None, None, None)


@pytest.mark.parametrize("confirmed", [True, False])
def test_service_status_after_confirmation_or_cancellation(tmp_path, monkeypatch, confirmed):
    service = {"id": 5, "name": "Роуминг", "price_rub": 0, "conditions": "Связь в поездках.",
               "is_active": True, "can_deactivate": True}
    reads = []

    def stand(request):
        reads.append((request.method, request.url.path, request.headers["Authorization"]))
        return httpx.Response(200, json={"available_services": [service]})

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    tc = client_with_stand(stand)
    try:
        question = "Отключи роуминг"
        first = events(tc.post("/chat", json={"message": question}, headers={"Authorization": TOKEN}))[-1]
        assert first["buttons"][0]["action"] == "deactivate"
        if confirmed:
            service.update(is_active=False, can_deactivate=False)

        # Одинаковая история в обоих случаях, как после закрытия окна услуги в приложении.
        history = [{"role": "user", "content": question}, {"role": "assistant", "content": first["text"]}]
        second = events(tc.post("/chat", json={"message": question, "history": history},
                                headers={"Authorization": TOKEN}))[-1]
        if confirmed:
            assert "уже отключена" in second["text"] and not second.get("buttons")
        else:
            assert second["buttons"] == first["buttons"]
        assert reads == [("GET", "/profile", TOKEN)] * 2
    finally:
        tc.__exit__(None, None, None)


def test_proactive_hint_reflects_current_profile():
    from pathlib import Path
    fixture = Path(__file__).parent / "fixtures/internet_negative_balance.json"
    profile = json.loads(fixture.read_text(encoding="utf-8"))
    calls = []

    def stand(request):
        calls.append((request.method, request.url.path, request.headers["Authorization"]))
        return httpx.Response(200, json=profile)

    tc = client_with_stand(stand)
    try:
        def hint():
            response = tc.post("/chat/proactive", headers={"Authorization": TOKEN})
            response.raise_for_status()
            return response.json()

        assert hint()["message"] == "Не работает интернет"
        # Пополнили с запасом: ни причины «нет интернета», ни нехватки на абонплату — плашки нет
        profile["billing"]["balance"] = [{"sum": "1000"}]
        assert hint() is None
        profile.clear()
        assert hint() is None
        assert calls == [("GET", "/profile", TOKEN)] * 3
    finally:
        tc.__exit__(None, None, None)
