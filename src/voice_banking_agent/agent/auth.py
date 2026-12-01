"""Auth state machine for one call. Pure Python: the bank client is passed in, nothing here knows about audio."""

import datetime as dt
import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from enum import StrEnum

from voice_banking_agent import telemetry
from voice_banking_agent.agent import metrics
from voice_banking_agent.agent.bank import BankError
from voice_banking_agent.agent.speech import LINES, attempts_phrase, balance_line, digits_in_words

log = logging.getLogger("voice_banking_agent.agent.auth")


class State(StrEnum):
    UNKNOWN = "UNKNOWN"
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"
    LOCKED = "LOCKED"
    HANDED_OFF = "HANDED_OFF"


TOOLS_BY_STATE: dict[State, list[str]] = {
    State.UNKNOWN: [],
    State.UNVERIFIED: ["verify_date_of_birth", "request_human"],
    State.VERIFIED: ["get_balance", "request_human"],
    State.LOCKED: ["request_human"],
    State.HANDED_OFF: [],
}

_REASON = {
    "greeting": "greeting",
    "greeting_locked": "greeting",
    "unknown_caller": "greeting",
    "verified": "auth",
    "mismatch": "auth",
    "locked": "auth",
    "dob_unclear": "auth",
    "need_verify": "auth",
    "reverify": "auth",
    "balance_one": "balance",
    "balance_many": "balance",
    "handoff": "handoff",
    "bank_down": "error",
}
_DOB = re.compile(r"\d{4}-\d{2}-\d{2}")


def _say(key: str, **fields) -> str:
    metrics.avoided.labels(_REASON[key]).inc()
    return LINES[key].format(**fields)


def _parse_dob(text: str) -> str | None:
    """Return YYYY-MM-DD if it is a real date from 1900-01-01 to today, else None."""
    text = text.strip()
    if not _DOB.fullmatch(text):
        return None
    try:
        d = dt.date.fromisoformat(text)
    except ValueError:
        return None
    return text if dt.date(1900, 1, 1) <= d <= dt.date.today() else None


class Call:
    on_state_change: Callable[[State], Awaitable[None] | None] | None = None

    def __init__(self, bank, call_id: str):
        self.bank = bank
        self.call_id = call_id
        self.state: State | None = None  # None until start() has run
        self.customer_id: int | None = None
        self.first_name: str | None = None
        self.session: str | None = None
        self.balance_served = False  # for the call's outcome (see outcome())
        self.bank_error = False

    @property
    def ended(self) -> bool:
        return self.state is State.UNKNOWN

    async def _set(self, new: State) -> None:
        old = self.state
        if new == old:
            return
        self.state = new
        telemetry.log(log, logging.INFO, "state change", **{"from": old, "to": new}, customer_id=self.customer_id)
        if self.on_state_change:
            result = self.on_state_change(new)
            if inspect.isawaitable(result):
                await result

    def outcome(self) -> str:
        """How the call ended, for metrics and the call ended log line. The first match wins."""
        if self.state is State.HANDED_OFF:
            return "handed_off"
        if self.balance_served:
            return "resolved"
        if self.bank_error:
            return "bank_down"
        if self.state is State.LOCKED:
            return "locked"
        if self.state is State.UNKNOWN:
            return "unknown_caller"
        return "abandoned"

    def _down(self, err: BankError) -> str:
        self.bank_error = True
        telemetry.log(log, logging.WARNING, "core bank error", op=err.op, status=err.status)
        return _say("bank_down")

    async def start(self, phone: str | None) -> str:
        if not phone:
            await self._set(State.UNKNOWN)
            return _say("unknown_caller")
        try:
            who = await self.bank.lookup(phone)
        except BankError as err:
            await self._set(State.UNKNOWN)
            return _say("unknown_caller") if err.status == 404 else self._down(err)
        self.customer_id = who["customer_id"]
        self.first_name = who["first_name"]
        if who["status"] == "active":
            await self._set(State.UNVERIFIED)
            return _say("greeting", first_name=self.first_name)
        await self._set(State.LOCKED)
        return _say("greeting_locked", first_name=self.first_name)

    async def verify_dob(self, date_of_birth: str) -> str:
        if self.state is not State.UNVERIFIED:  # tools are gated by state; this is the second layer
            return _say(
                {State.VERIFIED: "verified", State.LOCKED: "locked"}.get(self.state, "need_verify"),
                first_name=self.first_name,
            )
        dob = _parse_dob(date_of_birth)
        if dob is None:
            metrics.auth_attempts.labels("invalid").inc()
            telemetry.log(log, logging.INFO, "verify", outcome="invalid", customer_id=self.customer_id)
            return _say("dob_unclear")
        try:
            r = await self.bank.verify(self.customer_id, dob)
        except BankError as err:
            return self._down(err)
        if r["verified"]:
            outcome, line = "ok", "verified"
            self.session = r.get("session")
            await self._set(State.VERIFIED)
        elif r["locked"]:
            outcome, line = "locked", "locked"
            await self._set(State.LOCKED)
        else:
            outcome, line = "mismatch", "mismatch"
        metrics.auth_attempts.labels(outcome).inc()
        left = r["attempts_left"]
        telemetry.log(log, logging.INFO, "verify", outcome=outcome, attempts_left=left, customer_id=self.customer_id)
        return _say(line, first_name=self.first_name, attempts=attempts_phrase(left))

    async def balance(self) -> str:
        if self.state is not State.VERIFIED or self.session is None:
            return _say("need_verify")
        try:
            accounts = await self.bank.accounts(self.customer_id, self.session)
        except BankError as err:
            if err.status != 401:
                return self._down(err)
            self.session = None
            await self._set(State.UNVERIFIED)
            return _say("reverify")
        line = balance_line(accounts)
        metrics.avoided.labels("balance").inc()
        self.balance_served = True
        return line

    async def request_human(self) -> str:
        if self.state not in (State.UNVERIFIED, State.VERIFIED, State.LOCKED):
            return _say("bank_down")
        summary = f"Caller asked for a human. State: {self.state}. Topic: balance enquiry."
        try:
            ticket = await self.bank.handoff(self.customer_id, summary)
        except BankError as err:
            return self._down(err)
        await self._set(State.HANDED_OFF)
        return _say("handoff", ref_last4=digits_in_words(ticket["ticket_no"][-4:]))
