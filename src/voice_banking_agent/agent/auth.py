"""Auth state machine for one call. Pure Python: the bank client is passed in, nothing here knows about audio."""

import datetime as dt
import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from enum import StrEnum

from voice_banking_agent import telemetry
from voice_banking_agent.agent import dates, metrics
from voice_banking_agent.agent.bank import BankError
from voice_banking_agent.agent.speech import LINES, attempts_phrase, balance_line, digits_in_words

log = logging.getLogger("voice_banking_agent.agent.auth")


class State(StrEnum):
    UNKNOWN = "UNKNOWN"
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"
    LOCKED = "LOCKED"
    HANDED_OFF = "HANDED_OFF"


_REASON = {
    "greeting": "greeting",
    "greeting_locked": "greeting",
    "unknown_caller": "greeting",
    "verified": "auth",
    "mismatch": "auth",
    "locked": "auth",
    "dob_unclear": "auth",
    "dob_year": "auth",
    "dob_partial": "auth",
    "still_locked": "auth",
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
        self.turn = 0  # caller turns heard so far (hear())
        self.finalised = 0  # speech-to-text finalises sent in quiet (main._finalise_in_quiet), for the logs
        self._dob_turn = -1
        self._checking: str | None = (
            None  # the date at the bank right now  # the caller turn of the last bank verify: at most one per turn
        )
        self._mismatched: dict[str, str] = {}  # date -> its reply: a date the bank refused is never sent again
        self._heard: list[str] = []  # caller turns since the last verify, so a date split across two turns parses
        self._handoff_line: str | None = None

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

    async def hear(self, text: str) -> str | None:
        """A caller's final transcript. While UNVERIFIED a spoken date is checked here, in code, with no LLM.

        Returns the line to speak ("" for nothing), or None when there is no date and the LLM should answer.
        """
        self.turn += 1
        if self.state is not State.UNVERIFIED:
            return None
        self._heard = [*self._heard[-1:], text]
        dob, parts = dates.parse(text)
        joined = False
        if dob is None and len(self._heard) == 2:  # "first of January" ... "two thousand"
            dob, both = dates.parse(" ".join(self._heard))
            parts, joined = parts or both, dob is not None
        # which parts of a date were heard, never the words: enough to see why a turn went to the LLM
        telemetry.log(
            log, logging.INFO, "date heard", parts=",".join(sorted(parts)), complete=dob is not None, joined=joined
        )
        if dob is not None:
            return await self.verify_dob(dob)
        if not parts:
            return None
        return _say("dob_year" if parts == {"day", "month"} else "dob_partial")

    async def verify_dob(self, date_of_birth: str) -> str:
        if self.state is State.LOCKED:
            return _say("still_locked")
        if self.state is State.HANDED_OFF and self._handoff_line:
            return self._handoff_line
        if self.state is not State.UNVERIFIED:  # every tool is declared in every state; the gate is here
            return _say("verified" if self.state is State.VERIFIED else "need_verify", first_name=self.first_name)
        dob = _parse_dob(date_of_birth)
        if dob is None:
            metrics.auth_attempts.labels("invalid").inc()
            telemetry.log(log, logging.INFO, "verify", outcome="invalid", customer_id=self.customer_id)
            return _say("dob_unclear")
        if dob in self._mismatched:  # the same date again (or one utterance split in two): no second attempt
            telemetry.log(log, logging.INFO, "verify", outcome="repeat", customer_id=self.customer_id)
            return self._mismatched[dob]
        if self._dob_turn == self.turn or dob == self._checking:  # same turn, or this date is at the bank now
            telemetry.log(log, logging.INFO, "verify", outcome="same_turn", customer_id=self.customer_id)
            return ""
        self._dob_turn, self._checking = self.turn, dob  # before the await: a concurrent call sees them
        self._heard = []
        try:
            r = await self.bank.verify(self.customer_id, dob)
        except BankError as err:
            return self._down(err)
        finally:
            self._checking = None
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
        reply = _say(line, first_name=self.first_name, attempts=attempts_phrase(left))
        if outcome == "mismatch":
            self._mismatched[dob] = reply
        return reply

    async def balance(self) -> str:
        if self.state is State.LOCKED:
            return _say("still_locked")
        if self.state is State.HANDED_OFF and self._handoff_line:
            return self._handoff_line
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
        if self.state is State.HANDED_OFF and self._handoff_line:
            return self._handoff_line  # asked again: the same reference, no second ticket
        if self.state not in (State.UNVERIFIED, State.VERIFIED, State.LOCKED):
            return _say("bank_down")
        summary = f"Caller asked for a human. State: {self.state}. Topic: balance enquiry."
        try:
            ticket = await self.bank.handoff(self.customer_id, summary)
        except BankError as err:
            return self._down(err)
        await self._set(State.HANDED_OFF)
        self._handoff_line = _say("handoff", ref_last4=digits_in_words(ticket["ticket_no"][-4:]))
        return self._handoff_line
