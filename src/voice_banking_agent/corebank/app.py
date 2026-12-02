"""Mock core-banking API for the fictional Gyaan Bank.

Stands in for a bank's core system the way a real voice agent would meet it: over HTTP, with a service
token, and with every record scoped to one customer. Full account and card numbers never leave it.

Every route under /v1/customers/{customer_id}/... checks ownership in SQL, so a wrong id from the agent
returns 404 instead of another customer's data.
"""

import datetime as dt
import hashlib
import hmac
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from voice_banking_agent import telemetry
from voice_banking_agent.config import refuse_example_secrets
from voice_banking_agent.corebank import faults

refuse_example_secrets()
telemetry.setup("corebank")
log = logging.getLogger("corebank")
PsycopgInstrumentor().instrument()

pool = ConnectionPool(
    os.environ.get("DATABASE_URL", ""),
    min_size=1,
    max_size=10,
    open=False,
    kwargs={"row_factory": dict_row, "autocommit": True},
)


@asynccontextmanager
async def lifespan(_app):
    pool.open()
    yield
    pool.close()


app = FastAPI(title="Gyaan Bank core banking (mock)", version="1", docs_url="/docs", lifespan=lifespan)

LOCK_AFTER = 3


SESSION_TTL_S = 30 * 60


def _required_secret(name: str) -> str:
    """Fail closed: an unset or short secret stops the service at boot instead of matching an empty header."""
    value = os.environ.get(name, "")
    if len(value) < 16:
        raise RuntimeError(f"{name} must be set to at least 16 characters")
    return value


SERVICE_TOKEN = _required_secret("CORE_BANK_TOKEN")
ADMIN_TOKEN = _required_secret("ADMIN_TOKEN")
# Known limit: per-process signing key, so a restart ends every session and callers verify again.
# A shared secret is needed if this API ever runs as more than one process.
_SESSION_KEY = secrets.token_bytes(32)


def _bearer(authorization: str, expected: str) -> bool:
    return secrets.compare_digest(authorization.encode(), f"Bearer {expected}".encode())


def service_auth(authorization: Annotated[str, Header()] = "") -> None:
    if not _bearer(authorization, SERVICE_TOKEN):
        raise HTTPException(401, "bad service token")


def admin_auth(authorization: Annotated[str, Header()] = "") -> None:
    if not _bearer(authorization, ADMIN_TOKEN):
        raise HTTPException(401, "bad admin token")


def _sign(customer_id: int, expires: int, call: str) -> str:
    return hmac.new(_SESSION_KEY, f"{customer_id}.{expires}.{call}".encode(), hashlib.sha256).hexdigest()


def issue_session(customer_id: int) -> str:
    expires = int(time.time()) + SESSION_TTL_S
    return f"{customer_id}.{expires}.{_sign(customer_id, expires, telemetry.call_id.get())}"


def check_session(customer_id: int, token: str) -> None:
    """The service token proves the caller is our agent; this proves *this* customer passed the second factor,
    on this call, recently, and is still active. A wrong or hallucinated customer id fails here."""
    try:
        cid, expires, sig = token.split(".")
        valid = (
            int(cid) == customer_id
            and int(expires) > time.time()
            and hmac.compare_digest(sig, _sign(customer_id, int(expires), telemetry.call_id.get()))
        )
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(401, "customer not verified on this call")
    if one("SELECT status FROM customers WHERE id = %s", customer_id)["status"] != "active":
        raise HTTPException(403, "customer is not active")


def verified_customer(customer_id: int, x_customer_session: Annotated[str, Header()] = "") -> None:
    check_session(customer_id, x_customer_session)


@app.middleware("http")
async def call_context(request: Request, call_next):
    cid = request.headers.get("x-call-id", "")
    telemetry.call_id.set(cid)
    trace.get_current_span().set_attribute("call_id", cid)  # find a call's server spans in Tempo
    start = time.perf_counter()
    status = None
    if not request.url.path.startswith(("/admin", "/healthz")):
        status = await faults.apply(request.url.path)
    response = JSONResponse({"detail": "injected fault"}, status) if status else await call_next(request)
    if request.url.path == "/healthz":
        return response
    telemetry.log(
        log,
        logging.WARNING if response.status_code >= 500 else logging.INFO,
        "request",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        duration_ms=round((time.perf_counter() - start) * 1000, 1),
        injected=bool(status),
    )
    return response


def q(sql: str, *args) -> list[dict]:
    with pool.connection() as conn:
        return conn.execute(sql, args).fetchall()


def one(sql: str, *args) -> dict:
    rows = q(sql, *args)
    if not rows:
        raise HTTPException(404, "not found")
    return rows[0]


@app.get("/healthz", include_in_schema=False)
def healthz():
    q("SELECT 1")
    return {"ok": True}


v1 = [Depends(service_auth)]
# Everything about one customer: service token plus a session from /verify for that customer.
v1c = [Depends(service_auth), Depends(verified_customer)]


# --- identity ---------------------------------------------------------------------------------------------


class LookupIn(BaseModel):
    phone: str = Field(pattern=r"^\+\d{10,15}$")


@app.post("/v1/customers/lookup", dependencies=v1)
def customer_lookup(body: LookupIn):
    """Caller ID lookup. Returns only what the agent needs to greet and to choose a language.

    POST, not GET: a phone number in the path would land in every trace and access log.
    """
    phone = body.phone
    c = one(
        "SELECT id, customer_ref, full_name, language, status, kyc_status, kyc_due_on FROM customers WHERE phone = %s",
        phone,
    )
    return {
        "customer_id": c["id"],
        "customer_ref": c["customer_ref"],
        "first_name": c["full_name"].split()[0],
        "language": c["language"],
        "status": c["status"],
        "kyc_status": c["kyc_status"],
        "kyc_due_on": c["kyc_due_on"],
    }


class VerifyIn(BaseModel):
    dob: dt.date | None = None
    card_last4: str | None = Field(None, pattern=r"^\d{4}$")


@app.post("/v1/customers/{customer_id}/verify", dependencies=v1)
def verify(customer_id: int, body: VerifyIn):
    """Second factor: date of birth or the last 4 digits of any of the customer's cards.

    Three wrong answers in a row lock the customer; only a human (branch or agent) unlocks.
    """
    if not (body.dob or body.card_last4):
        raise HTTPException(422, "send dob or card_last4")
    c = one("SELECT id, dob, status, failed_auth FROM customers WHERE id = %s", customer_id)
    if c["status"] != "active":
        telemetry.log(log, logging.WARNING, "verify refused", customer_id=customer_id, reason=c["status"])
        return {"verified": False, "locked": True, "reason": c["status"], "attempts_left": 0}
    ok = (
        body.dob == c["dob"]
        if body.dob
        else bool(q("SELECT 1 FROM cards WHERE customer_id = %s AND last4 = %s", customer_id, body.card_last4))
    )
    if ok:
        q("UPDATE customers SET failed_auth = 0 WHERE id = %s RETURNING id", customer_id)
        telemetry.log(
            log, logging.INFO, "verify ok", customer_id=customer_id, factor="dob" if body.dob else "card_last4"
        )
        return {
            "verified": True,
            "locked": False,
            "reason": None,
            "attempts_left": LOCK_AFTER,
            "session": issue_session(customer_id),
            "session_expires_in": SESSION_TTL_S,
        }
    row = one(
        "UPDATE customers SET failed_auth = failed_auth + 1, "
        "status = CASE WHEN failed_auth + 1 >= %s THEN 'locked' ELSE status END "
        "WHERE id = %s RETURNING failed_auth, status",
        LOCK_AFTER,
        customer_id,
    )
    locked = row["status"] == "locked"
    telemetry.log(
        log, logging.WARNING, "verify failed", customer_id=customer_id, failed=row["failed_auth"], locked=locked
    )
    return {
        "verified": False,
        "locked": locked,
        "reason": "locked" if locked else "mismatch",
        "attempts_left": max(LOCK_AFTER - row["failed_auth"], 0),
    }


# --- accounts and cards -----------------------------------------------------------------------------------


@app.get("/v1/customers/{customer_id}/accounts", dependencies=v1c)
def accounts(customer_id: int):
    return q(
        "SELECT id, kind, right(account_no, 4) AS account_last4, balance, status, "
        "(joint_holder_id IS NOT NULL OR customer_id <> %s) AS joint "
        "FROM accounts WHERE customer_id = %s OR joint_holder_id = %s ORDER BY id",
        customer_id,
        customer_id,
        customer_id,
    )


@app.get("/v1/customers/{customer_id}/accounts/{account_id}/transactions", dependencies=v1c)
def account_transactions(customer_id: int, account_id: int, limit: Annotated[int, Query(le=50)] = 10):
    one(
        "SELECT 1 FROM accounts WHERE id = %s AND (customer_id = %s OR joint_holder_id = %s)",
        account_id,
        customer_id,
        customer_id,
    )
    return q(
        "SELECT id, posted_at, amount, channel, description, suspicious FROM transactions "
        "WHERE account_id = %s ORDER BY posted_at DESC, id DESC LIMIT %s",
        account_id,
        limit,
    )


@app.get("/v1/customers/{customer_id}/cards", dependencies=v1c)
def cards(customer_id: int):
    return q(
        "SELECT id, kind, network, last4, status, expires_on, blocked_reason, blocked_at, credit_limit, "
        "outstanding, statement_date, due_date, min_due FROM cards WHERE customer_id = %s ORDER BY id",
        customer_id,
    )


@app.get("/v1/customers/{customer_id}/cards/{card_id}/transactions", dependencies=v1c)
def card_transactions(customer_id: int, card_id: int, limit: Annotated[int, Query(le=50)] = 10):
    card = one("SELECT kind, account_id FROM cards WHERE id = %s AND customer_id = %s", card_id, customer_id)
    if card["kind"] == "debit":  # debit spends post to the linked account
        return account_transactions(customer_id, card["account_id"], limit)
    return q(
        "SELECT id, posted_at, amount, channel, description, suspicious FROM transactions "
        "WHERE card_id = %s ORDER BY posted_at DESC, id DESC LIMIT %s",
        card_id,
        limit,
    )


class BlockIn(BaseModel):
    reason: Literal["lost", "stolen", "damaged", "suspicious"]


@app.post("/v1/customers/{customer_id}/cards/{card_id}/block", dependencies=v1c)
def block_card(customer_id: int, card_id: int, body: BlockIn):
    """Permanent. Idempotent: blocking a blocked card reports when it was blocked."""
    card = one(
        "SELECT id, last4, status, blocked_at FROM cards WHERE id = %s AND customer_id = %s", card_id, customer_id
    )
    if card["status"] == "blocked":
        return {
            "card_id": card_id,
            "last4": card["last4"],
            "status": "blocked",
            "already_blocked": True,
            "blocked_at": card["blocked_at"],
        }
    if card["status"] == "expired":
        raise HTTPException(409, "card expired")
    row = one(
        "UPDATE cards SET status = 'blocked', blocked_reason = %s, blocked_at = now() WHERE id = %s "
        "RETURNING blocked_at",
        body.reason,
        card_id,
    )
    telemetry.log(log, logging.INFO, "card blocked", customer_id=customer_id, card_id=card_id, reason=body.reason)
    return {
        "card_id": card_id,
        "last4": card["last4"],
        "status": "blocked",
        "already_blocked": False,
        "blocked_at": row["blocked_at"],
        "replacement_eta_days": 7,
        "replacement_fee": Decimal("236.00") if body.reason in ("lost", "stolen") else Decimal("0"),
    }


# --- loans and tickets ------------------------------------------------------------------------------------


@app.get("/v1/customers/{customer_id}/loans", dependencies=v1c)
def loans(customer_id: int):
    return q(
        "SELECT id, kind, right(loan_no, 4) AS loan_last4, principal, outstanding, rate_pct, emi, "
        "next_due_on, overdue_emis, status FROM loans WHERE customer_id = %s ORDER BY id",
        customer_id,
    )


class TicketIn(BaseModel):
    kind: Literal["dispute", "complaint", "handoff"]
    summary: str = Field(min_length=5, max_length=2000)
    transaction_id: int | None = None


SLA_DAYS = {"dispute": 30, "complaint": 7, "handoff": 1}


@app.post("/v1/customers/{customer_id}/tickets", dependencies=v1, status_code=201)
def create_ticket(customer_id: int, body: TicketIn, x_customer_session: Annotated[str, Header()] = ""):
    """Disputes and complaints need a verified customer. A plain handoff doesn't: a locked-out caller is
    exactly who needs a human, and the ticket reveals nothing about the account."""
    if body.kind != "handoff" or body.transaction_id is not None:
        check_session(customer_id, x_customer_session)
    one("SELECT 1 FROM customers WHERE id = %s", customer_id)
    if body.transaction_id is not None:  # only the customer's own transactions can be disputed
        txn = one(
            "SELECT t.amount FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id "
            "LEFT JOIN cards c ON c.id = t.card_id WHERE t.id = %s "
            "AND (a.customer_id = %s OR a.joint_holder_id = %s OR c.customer_id = %s)",
            body.transaction_id,
            customer_id,
            customer_id,
            customer_id,
        )
        if body.kind == "dispute" and txn["amount"] >= 0:
            raise HTTPException(422, "only a debit can be disputed")
        dup = q(
            "SELECT ticket_no, status, due_by FROM tickets WHERE customer_id = %s AND transaction_id = %s "
            "AND status <> 'resolved'",
            customer_id,
            body.transaction_id,
        )
        if dup:
            return JSONResponse(jsonable_encoder({**dup[0], "duplicate": True}), 200)
    row = one(
        "INSERT INTO tickets (ticket_no, customer_id, kind, transaction_id, summary, status, due_by) "
        "VALUES ('GBT-' || to_char(now(), 'YYMM') || '-' || lpad(nextval('ticket_seq')::text, 6, '0'), "
        "%s, %s, %s, %s, 'open', now() + make_interval(days => %s)) RETURNING ticket_no, status, due_by",
        customer_id,
        body.kind,
        body.transaction_id,
        body.summary,
        SLA_DAYS[body.kind],
    )
    telemetry.log(
        log, logging.INFO, "ticket created", customer_id=customer_id, kind=body.kind, ticket_no=row["ticket_no"]
    )
    return {**row, "duplicate": False}


@app.get("/v1/customers/{customer_id}/tickets", dependencies=v1c)
def tickets(customer_id: int):
    return q(
        "SELECT ticket_no, kind, summary, status, created_at, due_by FROM tickets WHERE customer_id = %s "
        "ORDER BY created_at DESC LIMIT 10",
        customer_id,
    )


# --- fault injection --------------------------------------------------------------------------------------


class FaultIn(BaseModel):
    target: str = Field(min_length=1, max_length=40)
    latency_ms: int = Field(0, ge=0, le=20_000)
    error_rate: float = Field(0, ge=0, le=1)
    timeout: bool = False


@app.get("/admin/faults", dependencies=[Depends(admin_auth)])
def get_faults():
    return faults.active()


@app.put("/admin/faults", dependencies=[Depends(admin_auth)])
def put_fault(body: FaultIn):
    faults.set_fault(faults.Fault(**body.model_dump()))
    telemetry.log(log, logging.WARNING, "fault set", **body.model_dump())
    return faults.active()


@app.delete("/admin/faults", dependencies=[Depends(admin_auth)])
def delete_faults(target: str | None = None):
    faults.clear(target)
    telemetry.log(log, logging.WARNING, "faults cleared", target=target or "*")
    return faults.active()


# Last, so the tracing middleware wraps call_context and request logs carry the trace id.
FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz")
