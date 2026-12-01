"""Async client for the core-bank API. Never logs request bodies, dates of birth or phone numbers."""

import logging
import os
import time
from decimal import Decimal

import httpx
from opentelemetry import metrics, trace

from voice_banking_agent import telemetry

log = logging.getLogger("voice_banking_agent.agent.bank")
_tracer = trace.get_tracer("voice_banking_agent.agent")
_tool_seconds = metrics.get_meter("voice_banking_agent.agent").create_histogram(
    "voice_tool_seconds",
    unit="s",
    description="Core-bank time per tool",
    explicit_bucket_boundaries_advisory=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3],
)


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
        with _tracer.start_as_current_span(f"corebank.{op}", attributes={"call_id": self.call_id}) as span:
            try:
                resp = await self._client.request(method, path, **kw)
                status = resp.status_code
                span.set_attribute("http.status_code", status)
            except httpx.HTTPError:
                pass
            seconds = time.perf_counter() - start
            _tool_seconds.record(seconds, {"tool": op})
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

    async def handoff(self, customer_id: int, summary: str) -> dict:
        return await self._request(
            "handoff", "POST", f"/v1/customers/{customer_id}/tickets", json={"kind": "handoff", "summary": summary}
        )

    async def aclose(self) -> None:
        await self._client.aclose()
