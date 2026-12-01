"""Core-banking API against a real Postgres. Runs when DATABASE_URL is set (make test, CI)."""

import datetime as dt
import os

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="needs Postgres (make test)")

os.environ.setdefault("CORE_BANK_TOKEN", "t")
os.environ.setdefault("ADMIN_TOKEN", "a")


@pytest.fixture(scope="module")
def api():
    from fastapi.testclient import TestClient

    from vaani.corebank.app import app
    from vaani.seed.generate import Generator, load

    load(os.environ["DATABASE_URL"], Generator(42, dt.date(2026, 12, 1)).build())
    with TestClient(app, headers={"Authorization": f"Bearer {os.environ['CORE_BANK_TOKEN']}"}) as client:
        yield client


def lookup(api, phone):
    return api.post("/v1/customers/lookup", json={"phone": phone}).json()


def test_needs_service_token(api):
    assert (
        api.post("/v1/customers/lookup", json={"phone": "+915000000001"}, headers={"Authorization": "x"}).status_code
        == 401
    )


def test_lookup_and_verify(api):
    c = lookup(api, "+915000000001")
    assert c["first_name"] == "Aarav" and c["language"] == "en"
    r = api.post(f"/v1/customers/{c['customer_id']}/verify", json={"dob": "1990-04-12"}).json()
    assert r["verified"] is True


def test_three_wrong_answers_lock(api):
    cid = lookup(api, "+915000000002")["customer_id"]
    results = [api.post(f"/v1/customers/{cid}/verify", json={"dob": "2000-01-01"}).json() for _ in range(3)]
    assert [r["attempts_left"] for r in results] == [2, 1, 0] and results[-1]["locked"] is True
    assert api.post(f"/v1/customers/{cid}/verify", json={"dob": "1994-09-03"}).json()["verified"] is False


def test_accounts_hide_full_numbers_and_scope_to_customer(api):
    cid = lookup(api, "+915000000001")["customer_id"]
    accounts = api.get(f"/v1/customers/{cid}/accounts").json()
    assert accounts and all(len(a["account_last4"]) == 4 and "account_no" not in a for a in accounts)
    other = lookup(api, "+915000000005")["customer_id"]
    assert api.get(f"/v1/customers/{other}/accounts/{accounts[0]['id']}/transactions").status_code == 404


def test_block_card_is_idempotent(api):
    cid = lookup(api, "+915000000004")["customer_id"]
    card = next(c for c in api.get(f"/v1/customers/{cid}/cards").json() if c["kind"] == "debit")
    first = api.post(f"/v1/customers/{cid}/cards/{card['id']}/block", json={"reason": "lost"}).json()
    again = api.post(f"/v1/customers/{cid}/cards/{card['id']}/block", json={"reason": "lost"}).json()
    assert first["already_blocked"] is False and again["already_blocked"] is True


def test_dispute_ticket_and_duplicate(api):
    cid = lookup(api, "+915000000003")["customer_id"]
    account = api.get(f"/v1/customers/{cid}/accounts").json()[0]
    txns = api.get(f"/v1/customers/{cid}/accounts/{account['id']}/transactions?limit=50").json()
    swiggy = next(t for t in txns if t["description"] == "UPI/Swiggy" and float(t["amount"]) == -642)
    body = {"kind": "dispute", "summary": "Charged twice for one Swiggy order", "transaction_id": swiggy["id"]}
    first = api.post(f"/v1/customers/{cid}/tickets", json=body)
    assert first.status_code == 201 and first.json()["ticket_no"].startswith("GBT-")
    assert api.post(f"/v1/customers/{cid}/tickets", json=body).json()["duplicate"] is True
    # a stranger's transaction can't be disputed
    assert api.post(f"/v1/customers/{cid + 1}/tickets", json=body).status_code == 404


def test_fault_injection(api):
    admin = {"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"}
    assert api.put("/admin/faults", json={"target": "loans", "error_rate": 1}, headers=admin).status_code == 200
    assert api.get("/v1/customers/1/loans").status_code == 503
    api.delete("/admin/faults", headers=admin)
    assert api.get("/v1/customers/1/loans").status_code == 200
