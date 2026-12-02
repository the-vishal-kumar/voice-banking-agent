"""Core-banking API against a real Postgres. Runs when DATABASE_URL is set (make test, CI)."""

import datetime as dt
import os

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="needs Postgres (make test)")

os.environ.setdefault("CORE_BANK_TOKEN", "test-core-bank-token")
os.environ.setdefault("ADMIN_TOKEN", "test-admin-token-1")

AARAV, PRIYA, ROHAN, MEERA, KABIR, ANANYA = (f"+9150000000{n:02d}" for n in (1, 2, 3, 4, 5, 6))
DOB = {AARAV: "1990-04-12", ROHAN: "1988-01-27", MEERA: "1979-11-15", KABIR: "1992-06-30"}


@pytest.fixture(scope="module")
def api():
    from fastapi.testclient import TestClient

    from voice_banking_agent.corebank.app import app
    from voice_banking_agent.seed.generate import Generator, load

    load(os.environ["DATABASE_URL"], Generator(42, dt.date(2026, 12, 1)).build())
    with TestClient(app, headers={"Authorization": f"Bearer {os.environ['CORE_BANK_TOKEN']}"}) as client:
        yield client


def lookup(api, phone):
    return api.post("/v1/customers/lookup", json={"phone": phone}).json()


def login(api, phone, call="call-1"):
    """Verify the caller; returns (customer_id, headers carrying the session for this call)."""
    cid = lookup(api, phone)["customer_id"]
    r = api.post(f"/v1/customers/{cid}/verify", json={"dob": DOB[phone]}, headers={"x-call-id": call}).json()
    assert r["verified"] is True
    return cid, {"x-customer-session": r["session"], "x-call-id": call}


def test_needs_service_token(api):
    r = api.post("/v1/customers/lookup", json={"phone": AARAV}, headers={"Authorization": "Bearer "})
    assert r.status_code == 401


def test_secrets_fail_closed(monkeypatch):
    from voice_banking_agent.corebank.app import _required_secret

    monkeypatch.setenv("SOME_TOKEN", "")
    with pytest.raises(RuntimeError):
        _required_secret("SOME_TOKEN")


def test_lookup_and_verify(api):
    c = lookup(api, AARAV)
    assert c["first_name"] == "Aarav" and c["language"] == "en"
    login(api, AARAV)


def test_customer_data_needs_a_session_for_that_customer(api):
    cid, headers = login(api, AARAV)
    assert api.get(f"/v1/customers/{cid}/accounts").status_code == 401  # no session
    assert api.get(f"/v1/customers/{cid}/accounts", headers=headers).status_code == 200
    other = lookup(api, KABIR)["customer_id"]
    assert api.get(f"/v1/customers/{other}/accounts", headers=headers).status_code == 401  # someone else
    stolen = {**headers, "x-call-id": "another-call"}
    assert api.get(f"/v1/customers/{cid}/accounts", headers=stolen).status_code == 401  # session from another call


def test_three_wrong_answers_lock(api):
    cid = lookup(api, PRIYA)["customer_id"]
    results = [api.post(f"/v1/customers/{cid}/verify", json={"dob": "2000-01-01"}).json() for _ in range(3)]
    assert [r["attempts_left"] for r in results] == [2, 1, 0] and results[-1]["locked"] is True
    r = api.post(f"/v1/customers/{cid}/verify", json={"dob": "1994-09-03"}).json()
    assert r["verified"] is False and "session" not in r


def test_accounts_hide_full_numbers_and_scope_to_customer(api):
    cid, headers = login(api, AARAV)
    accounts = api.get(f"/v1/customers/{cid}/accounts", headers=headers).json()
    assert accounts and all(len(a["account_last4"]) == 4 and "account_no" not in a for a in accounts)
    other, other_headers = login(api, KABIR)
    r = api.get(f"/v1/customers/{other}/accounts/{accounts[0]['id']}/transactions", headers=other_headers)
    assert r.status_code == 404


def test_block_card_is_idempotent(api):
    cid, headers = login(api, MEERA)
    card = next(c for c in api.get(f"/v1/customers/{cid}/cards", headers=headers).json() if c["kind"] == "debit")
    url = f"/v1/customers/{cid}/cards/{card['id']}/block"
    first = api.post(url, json={"reason": "lost"}, headers=headers).json()
    again = api.post(url, json={"reason": "lost"}, headers=headers).json()
    assert first["already_blocked"] is False and again["already_blocked"] is True


def test_dispute_ticket_and_duplicate(api):
    cid, headers = login(api, ROHAN)
    account = api.get(f"/v1/customers/{cid}/accounts", headers=headers).json()[0]
    txns = api.get(f"/v1/customers/{cid}/accounts/{account['id']}/transactions?limit=50", headers=headers).json()
    swiggy = next(t for t in txns if t["description"] == "UPI/Swiggy" and float(t["amount"]) == -642)
    body = {"kind": "dispute", "summary": "Charged twice for one Swiggy order", "transaction_id": swiggy["id"]}
    first = api.post(f"/v1/customers/{cid}/tickets", json=body, headers=headers)
    assert first.status_code == 201 and first.json()["ticket_no"].startswith("GBT-")
    assert api.post(f"/v1/customers/{cid}/tickets", json=body, headers=headers).json()["duplicate"] is True
    assert api.post(f"/v1/customers/{cid}/tickets", json=body).status_code == 401  # disputes need a session
    # someone else's transaction can't be disputed (transaction 1 is Aarav's)
    stranger = {**body, "transaction_id": 1}
    assert api.post(f"/v1/customers/{cid}/tickets", json=stranger, headers=headers).status_code == 404


def test_duplicate_dispute_returns_the_same_due_by(api):  # A17
    cid, headers = login(api, ROHAN)
    account = api.get(f"/v1/customers/{cid}/accounts", headers=headers).json()[0]
    txns = api.get(f"/v1/customers/{cid}/accounts/{account['id']}/transactions?limit=50", headers=headers).json()
    swiggy = next(t for t in txns if t["description"] == "UPI/Swiggy" and float(t["amount"]) == -642)
    body = {"kind": "dispute", "summary": "Charged twice for one Swiggy order", "transaction_id": swiggy["id"]}
    first = api.post(f"/v1/customers/{cid}/tickets", json=body, headers=headers).json()  # new, or the earlier one
    again = api.post(f"/v1/customers/{cid}/tickets", json=body, headers=headers)
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["due_by"] and again.json()["due_by"] == first["due_by"]


def test_only_a_debit_can_be_disputed(api):
    cid, headers = login(api, ROHAN)
    account = api.get(f"/v1/customers/{cid}/accounts", headers=headers).json()[0]
    txns = api.get(f"/v1/customers/{cid}/accounts/{account['id']}/transactions?limit=50", headers=headers).json()
    credit = next(t for t in txns if float(t["amount"]) > 0)  # the salary posts on the 1st, the seed day
    body = {"kind": "dispute", "summary": "I do not recognise this credit", "transaction_id": credit["id"]}
    r = api.post(f"/v1/customers/{cid}/tickets", json=body, headers=headers)
    assert r.status_code == 422 and r.json() == {"detail": "only a debit can be disputed"}


def test_demo_caller_ids_follow_the_list_order(api):  # A19
    from voice_banking_agent.seed.generate import DEMO_CALLERS

    for i, (_, phone, *_rest) in enumerate(DEMO_CALLERS, start=1):
        assert lookup(api, phone)["customer_id"] == i


def test_locked_caller_can_still_reach_a_human(api):
    cid = lookup(api, ANANYA)["customer_id"]
    body = {"kind": "handoff", "summary": "Locked out after failed checks; wants to speak to someone"}
    assert api.post(f"/v1/customers/{cid}/tickets", json=body).status_code == 201
    assert api.get(f"/v1/customers/{cid}/accounts").status_code == 401


def test_fault_injection(api):
    cid, headers = login(api, AARAV)
    admin = {"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"}
    assert api.put("/admin/faults", json={"target": "loans", "error_rate": 1}, headers=admin).status_code == 200
    assert api.get(f"/v1/customers/{cid}/loans", headers=headers).status_code == 503
    api.delete("/admin/faults", headers=admin)
    assert api.get(f"/v1/customers/{cid}/loans", headers=headers).status_code == 200
