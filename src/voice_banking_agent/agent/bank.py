"""Async client for the core-bank API. Never logs request bodies, dates of birth or phone numbers."""

import logging
import os
import time
from decimal import Decimal

import httpx
from opentelemetry import propagate, trace

from voice_banking_agent import telemetry
from voice_banking_agent.agent import metrics

log = logging.getLogger("voice_banking_agent.agent.bank")
_tracer = trace.get_tracer("voice_banking_agent.agent")


# the span keeps the exact op; the metric label is capped to a few values
_METRIC_OP = {"transactions": "read", "cards": "read", "loans": "read", "block": "write", "dispute": "write"}


class BankError(Exception):
    def __init__(self, status: int | None, op: str):
        super().__init__(f"core bank {op} failed, status {status}")
        self.status = status  # None means timeout or connection error
        self.op = op


class Bank:
    def __init__(self, call_id: str, base_url: str | None = None, token: str | None = None):
        self.call_id = call_id
        self._client = httpx.AsyncClient(
            base_url=base_url or os.environ.get("CORE_BANK_URL", "http://localhost:8100"),
            timeout=3,
            headers={
                "Authorization": f"Bearer {token if token is not None else os.environ.get('CORE_BANK_TOKEN', '')}",
                "x-call-id": call_id,
            },
        )

    async def _request(self, op: str, method: str, path: str, **kw):
        start = time.perf_counter()
        status = None
        resp = None
        with _tracer.start_as_current_span(
            f"corebank.{op}",
            context=telemetry.call_context(),
            kind=trace.SpanKind.CLIENT,
            attributes={"call_id": self.call_id, "server.address": "corebank"},
        ) as span:
            # traceparent from this span, so the core bank's server span joins the call's trace
            headers = dict(kw.pop("headers", None) or {})
            propagate.inject(headers, context=trace.set_span_in_context(span))
            try:
                resp = await self._client.request(method, path, headers=headers, **kw)
                status = resp.status_code
                span.set_attribute("http.status_code", status)
            except httpx.HTTPError:
                pass
            seconds = time.perf_counter() - start
            metrics.tool_seconds.labels(metrics.capped(_METRIC_OP.get(op, op), metrics.BANK_OPS)).observe(seconds)
            telemetry.log(
                log,
                logging.INFO if status is not None and status < 400 else logging.WARNING,
                "core bank call",
                op=op,
                status=status,
                duration_ms=round(seconds * 1000, 1),
            )
            if resp is None or not resp.is_success:
                raise BankError(status, op)
            try:
                return resp.json()
            except ValueError:
                raise BankError(status, op) from None

    async def lookup(self, phone: str) -> dict:
        return await self._request("lookup", "POST", "/v1/customers/lookup", json={"phone": phone})

    async def verify(self, customer_id: int, dob: str) -> dict:
        return await self._request("verify", "POST", f"/v1/customers/{customer_id}/verify", json={"dob": dob})

    async def accounts(self, customer_id: int, session: str) -> list[dict]:
        rows = await self._request(
            "accounts", "GET", f"/v1/customers/{customer_id}/accounts", headers={"x-customer-session": session}
        )
        return [{**a, "balance": Decimal(str(a["balance"]))} for a in rows]

    async def _get(self, op: str, path: str, session: str):
        return await self._request(op, "GET", path, headers={"x-customer-session": session})

    async def transactions(self, customer_id: int, session: str, *, account_id=None, card_id=None) -> list[dict]:
        """The last 50 rows of an account or a card, newest first; amount < 0 is money out."""
        where = f"accounts/{account_id}" if account_id is not None else f"cards/{card_id}"
        rows = await self._get("transactions", f"/v1/customers/{customer_id}/{where}/transactions?limit=50", session)
        return [{**t, "amount": Decimal(str(t["amount"]))} for t in rows]

    async def cards(self, customer_id: int, session: str) -> list[dict]:
        return await self._get("cards", f"/v1/customers/{customer_id}/cards", session)

    async def loans(self, customer_id: int, session: str) -> list[dict]:
        return await self._get("loans", f"/v1/customers/{customer_id}/loans", session)

    async def block(self, customer_id: int, session: str, card_id: int, reason: str) -> dict:
        return await self._request(
            "block",
            "POST",
            f"/v1/customers/{customer_id}/cards/{card_id}/block",
            json={"reason": reason},
            headers={"x-customer-session": session},
        )

    async def dispute(self, customer_id: int, session: str, transaction_id: int, summary: str) -> dict:
        return await self._request(
            "dispute",
            "POST",
            f"/v1/customers/{customer_id}/tickets",
            json={"kind": "dispute", "summary": summary, "transaction_id": transaction_id},
            headers={"x-customer-session": session},
        )

    async def handoff(self, customer_id: int, summary: str) -> dict:
        return await self._request(
            "handoff", "POST", f"/v1/customers/{customer_id}/tickets", json={"kind": "handoff", "summary": summary}
        )

    async def aclose(self) -> None:
        await self._client.aclose()
