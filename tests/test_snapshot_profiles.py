import asyncio
import json
from pathlib import Path
import re

from fastapi.testclient import TestClient
import httpx
import pytest

from agent import app as app_module
from agent.rules.internet import KB_QUERIES
from agent.stand import StandClient
from scripts.snapshot_profiles import snapshot


def replay_cooling(path, monkeypatch, tmp_path):
    saved = json.loads(path.read_text(encoding="utf-8"))
    query = KB_QUERIES["cooling"]
    def replay(req):
        assert req.headers["Authorization"] == "Bearer offline-test-session"
        if req.url.path == "/profile":
            return httpx.Response(200, json=saved["profile"])
        assert req.url.path == "/kb/search" and req.url.params["q"] == query
        return httpx.Response(200, json={"results": saved["kb"][query]})

    monkeypatch.setattr(app_module, "LOG_DIR", tmp_path)
    with TestClient(app_module.app) as client:
        stand = client.app.state.stand
        replay_client = StandClient("https://fixture.invalid", transport=httpx.MockTransport(replay))
        client.app.state.stand = replay_client
        try:
            r = client.post("/chat", json={"message": "Не работает интернет"},
                            headers={"Authorization": "Bearer offline-test-session"})
            r.raise_for_status()
        finally:
            client.portal.call(replay_client.aclose)
            client.app.state.stand = stand
    events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
    assert events[0]["type"] == "status"
    reply = events[-1]
    assert "охлаждения" in reply["text"]
    button = reply["buttons"][0]
    if saved["profile"].get("cooling"):
        assert button == {"kind": "link", "label": "Пройти проверку", "url": "https://snapshot.invalid/check"}
    elif button["kind"] == "link":
        assert button["label"] == "Пройти проверку"
        assert any(button["url"] in a["text"] for a in saved["kb"][query])
    else:
        # Ссылки нет: кнопка «Пройти проверку» ведёт к инструкции, рядом — оператор; SMS в первом ответе не обещаем
        assert button == {"kind": "reply", "label": "Пройти проверку", "text": "Как пройти проверку (капчу)?"}
        assert reply["buttons"][1]["kind"] == "handoff" and "оператор" in reply["text"] and "SMS" not in reply["text"]
        assert any(re.search(r"смс|\bsms", a["text"], re.I) for a in saved["kb"][query])



@pytest.mark.parametrize("source", ["article", "profile", "sms"])
def test_capture_and_replay_cooling_without_network(tmp_path, monkeypatch, source):
    profile = {"owner": {"msisdn": "9000000002", "full_name": "PRIVATE"},
               "billing": {"services": {"service": [{"id": 2207, "is_blocked": False}], "ownTariffService": []}},
               "detalization": {"operations": [{"number": "PRIVATE", "price": 0}]}, "refresh_token": "PRIVATE"}
    article = {"title": "Период охлаждения", "section": "SIM",
               "text": "Пройти проверку: https://fixture.invalid/check", "extra": "PRIVATE"}
    if source == "profile":
        profile["cooling"] = {"captcha_url": "https://fixture.invalid/check?token=PRIVATE"}
    if source == "sms":
        article["text"] = "Для проверки воспользуйтесь капчей из SMS."
    calls = []
    def fetch(req):
        calls.append((req.method, req.url.path))
        assert req.headers["Authorization"] == "Bearer PRIVATE"
        body = profile if req.url.path == "/profile" else {"results": [article]}
        return httpx.Response(200, json=body)

    async def capture(case):
        stand = StandClient("https://fixture.invalid", transport=httpx.MockTransport(fetch))
        try:
            return await snapshot(stand, "Bearer PRIVATE", case, tmp_path)
        finally:
            await stand.aclose()

    path = asyncio.run(capture(2))
    assert calls == [("GET", "/profile"), ("GET", "/kb/search")]
    assert "PRIVATE" not in path.read_text(encoding="utf-8")
    replay_cooling(path, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="не соответствует"):
        asyncio.run(capture(3))
    assert not (tmp_path / "case-03.json").exists()


REAL_CASE_2 = Path(__file__).parent / "fixtures/stand/case-02.json"


@pytest.mark.skipif(not REAL_CASE_2.exists(), reason="Снимок абонента 2 ещё не получен")
def test_real_cooling_snapshot(monkeypatch, tmp_path):
    replay_cooling(REAL_CASE_2, monkeypatch, tmp_path)


def test_failed_kb_read_preserves_previous_snapshot(tmp_path):
    from agent.stand import StandError

    old = tmp_path / "case-02.json"
    old.write_text('{"previous": true}\n', encoding="utf-8")

    def fetch(req):
        if req.url.path == "/profile":
            return httpx.Response(200, json={"owner": {"msisdn": "9000000002"}})
        assert req.url.path == "/kb/search"
        return httpx.Response(503, json={"message": "Сервис недоступен"})

    async def run():
        stand = StandClient("https://fixture.invalid", transport=httpx.MockTransport(fetch))
        try:
            await snapshot(stand, "Bearer offline-test-session", 2, tmp_path)
        finally:
            await stand.aclose()

    with pytest.raises(StandError):
        asyncio.run(run())
    assert old.read_text(encoding="utf-8") == '{"previous": true}\n'
    assert list(tmp_path.iterdir()) == [old]
