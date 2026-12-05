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
    profile = json.loads((Path(__file__).parent / "fixtures" / fixture_name).read_text())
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
