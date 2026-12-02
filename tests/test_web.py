"""Web service: log hygiene (M2), public-demo limits (M3), access code (S3), security headers."""

import json
import logging

import pytest
from fastapi.testclient import TestClient

from voice_banking_agent import telemetry
from voice_banking_agent.seed.generate import DEMO_CALLERS
from voice_banking_agent.web import app as web
from voice_banking_agent.web.app import app

AARAV = "+915000000001"
HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "permissions-policy": "microphone=(self), camera=(), geolocation=(), payment=()",
    "cross-origin-opener-policy": "same-origin",
}
NOT_JSON = {"content-type": "text/plain"}


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    for name in ("DEMO_TOKENS_PER_MIN_PER_IP", "DEMO_CALLS_PER_DAY", "DEMO_ACCESS_CODE"):
        monkeypatch.delenv(name, raising=False)
    web._hits.clear()
    web._daily.update(day=None, n=0)


@pytest.fixture
def client():
    return TestClient(app)


def post(client, phone=AARAV, ip=None, **extra):
    return client.post("/token", json={"phone": phone, **extra}, headers={"X-Forwarded-For": ip} if ip else {})


def test_callers_shape(client):
    callers = client.get("/callers").json()
    assert len(callers) == 10
    assert set(callers[0]) == {"name", "phone", "scenario", "language", "dob"}
    assert callers[0] == {
        "name": "Aarav Sharma",
        "phone": AARAV,
        "scenario": "Balance and spends",
        "language": "en",
        "dob": "1990-04-12",
    }


def test_customer_id_is_seed_order():
    assert {p: i for p, (i, _) in web.PHONE_TO_CALLER.items()} == {c[1]: n + 1 for n, c in enumerate(DEMO_CALLERS)}


def test_token_log_has_customer_id_but_no_name_or_phone(client, caplog):
    caplog.set_level(logging.INFO)
    assert post(client, "+915000000002").status_code == 200
    lines = [telemetry.JsonFormatter().format(r) for r in caplog.records]
    issued = [json.loads(line) for line in lines if "token issued" in line]
    assert issued and issued[0]["customer_id"] == 2 and issued[0]["room"].startswith("call-")
    text = "\n".join(lines)
    assert "Priya" not in text and "Nair" not in text and "5000000002" not in text


def test_per_ip_limit_is_six_a_minute_with_retry_after(client):
    assert [post(client, ip="9.9.9.9").status_code for _ in range(6)] == [200] * 6
    r = post(client, ip="9.9.9.9")
    assert r.status_code == 429
    assert r.json() == {"detail": "too many calls from this address, try again in a minute"}
    assert 1 <= int(r.headers["retry-after"]) <= 60
    assert post(client, ip="8.8.8.8").status_code == 200  # another address is unaffected


def test_client_ip_is_the_last_forwarded_entry(client):
    for _ in range(6):
        post(client, ip="1.1.1.1, 7.7.7.7")
    assert post(client, ip="2.2.2.2, 7.7.7.7").status_code == 429  # same client behind a spoofed first entry
    assert post(client, ip="7.7.7.7, 3.3.3.3").status_code == 200


def test_no_forwarded_header_is_exempt_from_the_per_ip_limit(client):
    assert [post(client).status_code for _ in range(8)] == [200] * 8


def test_daily_cap(client, monkeypatch):
    monkeypatch.setenv("DEMO_CALLS_PER_DAY", "2")
    assert [post(client).status_code for _ in range(2)] == [200, 200]
    r = post(client)
    assert r.status_code == 429
    assert r.json() == {"detail": "the demo has reached today's call limit, try again tomorrow"}
    assert 0 < int(r.headers["retry-after"]) <= 86400


def test_only_a_200_counts(client, monkeypatch):
    monkeypatch.setenv("DEMO_CALLS_PER_DAY", "1")
    assert post(client, "+919999999999", ip="4.4.4.4").status_code == 400
    assert client.post("/token", content="{}", headers=NOT_JSON).status_code == 415
    assert web._daily["n"] == 0 and not any(web._hits.values())
    assert post(client, ip="4.4.4.4").status_code == 200


def test_non_json_is_415(client):
    r = client.post("/token", content=f'{{"phone":"{AARAV}"}}', headers=NOT_JSON)
    assert (r.status_code, r.json()) == (415, {"detail": "send JSON"})
    r = client.post("/token", content=f"phone={AARAV}", headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 415


def test_bad_body_is_rejected(client):
    assert client.post("/token", json={"nope": 1}).status_code == 422
    assert client.post("/token", content="{", headers={"content-type": "application/json"}).status_code == 422


def test_access_code(client, monkeypatch):
    monkeypatch.setenv("DEMO_ACCESS_CODE", "open-sesame")
    for extra in ({}, {"code": "wrong"}, {"code": "open-sesam"}):
        r = post(client, **extra)
        assert (r.status_code, r.json()) == (401, {"detail": "access code required"})
    assert post(client, code="open-sesame").status_code == 200


def test_metrics_reasons(client, monkeypatch):
    seen = []
    monkeypatch.setattr(web._rejected, "add", lambda n, attrs: seen.append(attrs["reason"]))
    monkeypatch.setenv("DEMO_TOKENS_PER_MIN_PER_IP", "1")
    post(client, ip="5.5.5.5")
    post(client, ip="5.5.5.5")
    post(client, "+919999999999")
    client.post("/token", content="x", headers=NOT_JSON)
    monkeypatch.setenv("DEMO_ACCESS_CODE", "c")
    post(client)
    monkeypatch.delenv("DEMO_ACCESS_CODE")
    monkeypatch.setenv("DEMO_CALLS_PER_DAY", "1")
    post(client)
    assert seen == ["rate_limit", "unknown_caller", "bad_request", "access_code", "daily_cap"]


def test_every_response_has_security_headers_and_hsts_only_over_https(client):
    responses = [
        client.get("/"),
        client.get("/callers"),
        client.get("/healthz"),
        client.get("/static/livekit-client.umd.js"),
        client.get("/nope"),
        post(client),  # 200
        post(client, "+919999999999"),  # 400
        client.post("/token", content="x", headers=NOT_JSON),  # 415
    ]
    for r in responses:
        assert {k: r.headers.get(k) for k in HEADERS} == HEADERS, r.request.url
        assert "strict-transport-security" not in r.headers
        assert not any(k.startswith("access-control-") for k in r.headers)  # no CORS
    assert "default-src 'none'" in responses[0].headers["content-security-policy"]  # CSP stays on the HTML
    https = {"X-Forwarded-Proto": "https"}
    for path in ("/", "/nope"):
        assert client.get(path, headers=https).headers["strict-transport-security"] == "max-age=31536000"
