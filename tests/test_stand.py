import asyncio
import base64
import json

import httpx
import pytest

from agent.stand import ForbiddenStandCall, StandClient, StandError, subscriber_from_token


def make_client(handler):
    return StandClient("https://stand.test", transport=httpx.MockTransport(handler))


def test_forbidden_path_never_leaves_the_process():
    calls = []
    client = make_client(lambda r: calls.append(r) or httpx.Response(200, json={}))
    with pytest.raises(ForbiddenStandCall):
        asyncio.run(client._request("POST", "/services/" + "confirm", "Bearer x"))
    assert calls == []


def test_profile_passes_token_and_returns_json():
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"owner": {"msisdn": "9000000001"}})

    data = asyncio.run(make_client(handler).profile("Bearer abc"))
    assert data["owner"]["msisdn"] == "9000000001"
    assert seen["auth"] == "Bearer abc"


def test_stand_error_keeps_code_and_message():
    client = make_client(lambda r: httpx.Response(401, json={"code": 10121, "message": "Токен истёк"}))
    with pytest.raises(StandError) as e:
        asyncio.run(client.profile("Bearer abc"))
    assert e.value.code == 10121 and str(e.value) == "Токен истёк"


def test_subscriber_from_token():
    payload = base64.urlsafe_b64encode(json.dumps({"subscriber_number": "9000000005"}).encode()).decode().rstrip("=")
    assert subscriber_from_token(f"Bearer h.{payload}.s") == "9000000005"
    assert subscriber_from_token("Bearer garbage") is None
