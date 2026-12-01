import asyncio
import os
import re
import subprocess
import sys
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from livekit import api

from voice_banking_agent.agent.auth import TOOLS_BY_STATE, Call, State
from voice_banking_agent.agent.bank import BankError
from voice_banking_agent.agent.main import drop_text_on_tool_turns, tools_for
from voice_banking_agent.agent.speech import LINES, balance_line, digits_in_words, rupees_in_words
from voice_banking_agent.web.app import app

RUPEES = [
    ("0", "zero rupees"),
    ("1", "one rupee"),
    ("0.01", "one paisa"),
    ("0.5", "fifty paise"),
    ("15", "fifteen rupees"),
    ("100", "one hundred rupees"),
    ("105", "one hundred and five rupees"),
    ("1050", "one thousand and fifty rupees"),
    ("2500", "two thousand, five hundred rupees"),
    ("21000.5", "twenty-one thousand rupees and fifty paise"),
    ("99999.99", "ninety-nine thousand, nine hundred and ninety-nine rupees and ninety-nine paise"),
    ("100000", "one lakh rupees"),
    ("100001", "one lakh and one rupees"),
    (
        "125150.46",
        "one lakh, twenty-five thousand, one hundred and fifty rupees and forty-six paise",
    ),
    ("1000000", "ten lakh rupees"),
    ("10000000", "one crore rupees"),
    (
        "12345678.9",
        "one crore, twenty-three lakh, forty-five thousand, six hundred and seventy-eight rupees and ninety paise",
    ),
    ("1000000000", "one hundred crore rupees"),
    ("10.005", "ten rupees and one paisa"),
    ("-2500", "minus two thousand, five hundred rupees"),
]
SALARY = {"kind": "salary", "account_last4": "4321", "balance": Decimal("125150.46"), "joint": False}
SALARY_LINE = (
    "The balance in your salary account ending four three two one is "
    "one lakh, twenty-five thousand, one hundred and fifty rupees and forty-six paise."
)


class Stub:
    """Stands in for Bank. script maps op -> list of replies (an exception instance is raised); the last repeats."""

    def __init__(self, **script):
        self.script = script
        self.calls = []

    def _reply(self, op, args):
        self.calls.append((op, *args))
        replies = self.script[op]
        r = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(r, Exception):
            raise r
        return r

    async def lookup(self, phone):
        return self._reply("lookup", (phone,))

    async def verify(self, customer_id, dob):
        return self._reply("verify", (customer_id, dob))

    async def accounts(self, customer_id, session):
        return self._reply("accounts", (customer_id, session))

    async def handoff(self, customer_id, summary):
        return self._reply("handoff", (customer_id, summary))


ACTIVE = {"customer_id": 7, "first_name": "Aarav", "status": "active"}
OK = {"verified": True, "locked": False, "attempts_left": 3, "session": "sess"}


def run(coro):
    return asyncio.run(coro)


def started(**script):
    """A Call started on an active customer."""
    stub = Stub(lookup=[ACTIVE], **script)
    call = Call(stub, "call-abc")
    assert run(call.start("+915000000001")) == LINES["greeting"].format(first_name="Aarav")
    return call, stub


@pytest.mark.parametrize(("amount", "words"), RUPEES)
def test_rupees_in_words(amount, words):
    assert rupees_in_words(amount) == words


def test_rupees_accepts_decimal_and_int():
    assert rupees_in_words(Decimal("2500")) == rupees_in_words(2500) == "two thousand, five hundred rupees"


def test_digits_in_words():
    assert digits_in_words("4321") == "four three two one"


def test_balance_template():
    assert balance_line([SALARY]) == SALARY_LINE
    joint = {**SALARY, "kind": "savings", "joint": True, "balance": 1, "account_last4": "0007"}
    assert balance_line([SALARY, joint]) == (
        "You have two accounts. Your salary account ending four three two one has "
        "one lakh, twenty-five thousand, one hundred and fifty rupees and forty-six paise. "
        "Your joint savings account ending zero zero zero seven has one rupee."
    )


def test_start_states():
    call = Call(Stub(lookup=[ACTIVE]), "c")
    assert call.state is None
    assert run(call.start("+91")) == LINES["greeting"].format(first_name="Aarav")
    assert call.state is State.UNVERIFIED and not call.ended

    locked = Call(Stub(lookup=[{**ACTIVE, "status": "locked"}]), "c")
    assert run(locked.start("+91")) == LINES["greeting_locked"].format(first_name="Aarav")
    assert locked.state is State.LOCKED

    missing = Call(Stub(lookup=[BankError(404, "lookup")]), "c")
    assert run(missing.start("+91")) == LINES["unknown_caller"]
    assert missing.state is State.UNKNOWN and missing.ended

    nophone = Stub(lookup=[ACTIVE])
    call = Call(nophone, "c")
    assert run(call.start(None)) == LINES["unknown_caller"]
    assert call.ended and nophone.calls == []

    for err in (BankError(503, "lookup"), BankError(None, "lookup")):
        down = Call(Stub(lookup=[err]), "c")
        assert run(down.start("+91")) == LINES["bank_down"]
        assert down.ended


def test_state_change_callback():
    seen = []

    async def on_change(state):
        seen.append(state)

    stub = Stub(lookup=[ACTIVE], verify=[OK])
    call = Call(stub, "c")
    call.on_state_change = on_change
    run(call.start("+91"))
    run(call.verify_dob("1990-04-12"))
    assert seen == [State.UNVERIFIED, State.VERIFIED]


def test_mismatch_then_locked():
    call, stub = started(
        verify=[
            {"verified": False, "locked": False, "attempts_left": 2},
            {"verified": False, "locked": False, "attempts_left": 1},
            {"verified": False, "locked": True, "attempts_left": 0},
        ]
    )
    assert "two attempts left" in run(call.verify_dob("1991-01-01"))
    assert call.state is State.UNVERIFIED
    assert "one attempt left" in run(call.verify_dob("1991-01-02"))
    assert call.state is State.UNVERIFIED
    assert run(call.verify_dob("1991-01-03")) == LINES["locked"]
    assert call.state is State.LOCKED
    assert [c[0] for c in stub.calls] == ["lookup", "verify", "verify", "verify"]


@pytest.mark.parametrize("bad", ["next april", "1990-13-45", "2090-01-01", "1899-12-31", "", "12/04/1990", "1990-4-12"])
def test_dob_unclear_makes_no_verify_call(bad):
    call, stub = started(verify=[OK])
    assert run(call.verify_dob(bad)) == LINES["dob_unclear"]
    assert call.state is State.UNVERIFIED
    assert [c[0] for c in stub.calls] == ["lookup"]


def test_verify_success_and_balance():
    call, stub = started(verify=[OK], accounts=[[SALARY]])
    assert run(call.verify_dob("1990-04-12")) == LINES["verified"].format(first_name="Aarav")
    assert call.state is State.VERIFIED and call.session == "sess"
    assert stub.calls[1] == ("verify", 7, "1990-04-12")
    assert run(call.balance()) == SALARY_LINE
    assert stub.calls[2] == ("accounts", 7, "sess")


def test_accounts_401_reverifies():
    call, _ = started(verify=[OK], accounts=[BankError(401, "accounts")])
    run(call.verify_dob("1990-04-12"))
    assert run(call.balance()) == LINES["reverify"]
    assert call.state is State.UNVERIFIED and call.session is None


@pytest.mark.parametrize("status", [500, 503, None, 403, 404, 422])
def test_bank_errors_keep_state(status):
    call, _ = started(verify=[BankError(status, "verify"), OK], accounts=[BankError(status, "accounts")])
    assert run(call.verify_dob("1990-04-12")) == LINES["bank_down"]
    assert call.state is State.UNVERIFIED
    run(call.verify_dob("1990-04-12"))
    assert call.state is State.VERIFIED
    assert run(call.balance()) == LINES["bank_down"]
    assert call.state is State.VERIFIED and call.session == "sess"


def test_handoff():
    call, stub = started(handoff=[{"ticket_no": "GBT-2612-000123"}])
    line = run(call.request_human())
    assert line == LINES["handoff"].format(ref_last4="zero one two three")
    assert call.state is State.HANDED_OFF
    assert stub.calls[1] == (
        "handoff",
        7,
        "Caller asked for a human. State: UNVERIFIED. Topic: balance enquiry.",
    )


def test_handoff_failure_keeps_state():
    call, _ = started(handoff=[BankError(500, "handoff")])
    assert run(call.request_human()) == LINES["bank_down"]
    assert call.state is State.UNVERIFIED


def test_tools_by_state_table():
    assert TOOLS_BY_STATE == {
        State.UNKNOWN: [],
        State.UNVERIFIED: ["verify_date_of_birth", "request_human"],
        State.VERIFIED: ["get_balance", "request_human"],
        State.LOCKED: ["request_human"],
        State.HANDED_OFF: [],
    }


@pytest.mark.parametrize("state", [None, State.UNKNOWN, State.UNVERIFIED, State.LOCKED, State.HANDED_OFF])
def test_balance_gate_makes_zero_requests(state):
    stub = Stub()
    call = Call(stub, "c")
    call.state = state
    call.session = None
    assert run(call.balance()) == LINES["need_verify"]
    call.state = State.VERIFIED  # verified but no session is still refused
    assert run(call.balance()) == LINES["need_verify"]
    call.state, call.session = state, "sess"  # a session alone does not open the gate
    if state is not State.VERIFIED:
        assert run(call.balance()) == LINES["need_verify"]
    assert stub.calls == []


def test_bank_client_requests_and_errors(monkeypatch):
    import functools

    import httpx

    from voice_banking_agent.agent import bank as bank_mod

    seen = []

    def handler(request):
        seen.append(request)
        path = request.url.path
        if path.endswith("/lookup"):
            return httpx.Response(404, json={"detail": "not found"})
        if path.endswith("/accounts"):
            return httpx.Response(200, json=[{"balance": "10.50"}, {"balance": 20.25}])
        if path.endswith("/tickets"):
            return httpx.Response(201, json={"ticket_no": "GBT-2612-000123"})
        raise httpx.ConnectTimeout("slow")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bank_mod.httpx, "AsyncClient", functools.partial(httpx.AsyncClient, transport=transport))

    async def go():
        b = bank_mod.Bank("call-x", base_url="http://bank", token="t")  # noqa: S106
        got = {}
        for name, coro in {
            "lookup": b.lookup("+91"),
            "verify": b.verify(7, "1990-04-12"),
            "accounts": b.accounts(7, "sess"),
            "handoff": b.handoff(7, "Caller asked for a human."),
        }.items():
            try:
                got[name] = await coro
            except BankError as err:
                got[name] = err
        await b.aclose()
        return got

    got = asyncio.run(go())
    assert all(r.headers["authorization"] == "Bearer t" and r.headers["x-call-id"] == "call-x" for r in seen)
    assert (got["lookup"].status, got["lookup"].op) == (404, "lookup")
    assert (got["verify"].status, got["verify"].op) == (None, "verify")
    assert [a["balance"] for a in got["accounts"]] == [Decimal("10.50"), Decimal("20.25")]
    assert got["handoff"]["ticket_no"] == "GBT-2612-000123"
    by_path = {r.url.path.rsplit("/", 1)[-1]: r for r in seen}
    assert by_path["accounts"].headers["x-customer-session"] == "sess"
    assert "x-customer-session" not in by_path["tickets"].headers


def test_tools_for_matches_table():
    for state, names in TOOLS_BY_STATE.items():
        assert [t.info.name for t in tools_for(state)] == names


# --- web --------------------------------------------------------------------------------------------------

AARAV = "+915000000001"


def test_callers_first_is_aarav():
    callers = TestClient(app).get("/callers").json()
    assert len(callers) == 10
    assert callers[0] == {"name": "Aarav Sharma", "phone": AARAV}


def test_token_unknown_phone_is_400():
    r = TestClient(app).post("/token", json={"phone": "+919999999999"})
    assert r.status_code == 400
    assert r.json() == {"detail": "unknown demo caller"}


def test_token_for_aarav_carries_phone_and_room_grant():
    r = TestClient(app).post("/token", json={"phone": AARAV})
    assert r.status_code == 200
    body = r.json()
    assert re.fullmatch(r"call-[0-9a-f]{12}", body["room"])
    claims = api.TokenVerifier(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"]).verify(body["token"])
    assert claims.attributes["phone"] == AARAV
    assert claims.identity == "caller-" + body["room"].removeprefix("call-")
    assert claims.video.room_join is True
    assert claims.video.room == body["room"]


def test_web_refuses_to_start_without_a_long_livekit_secret():
    env = {k: v for k, v in os.environ.items() if not k.startswith("LIVEKIT_")}
    env |= {"LIVEKIT_API_KEY": "k3y", "LIVEKIT_API_SECRET": "short"}
    r = subprocess.run([sys.executable, "-c", "import voice_banking_agent.web.app"], env=env, capture_output=True)  # noqa: S603
    assert r.returncode != 0 and b"LIVEKIT_API_SECRET" in r.stderr


def test_call_page_is_same_origin_only():
    r = TestClient(app).get("/")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self';" in csp and "cdn" not in r.text
    assert TestClient(app).get("/static/livekit-client.umd.js").status_code == 200


def test_text_next_to_a_tool_call_is_never_spoken():
    from livekit.agents import llm

    def chunk(content=None, call=False):
        calls = [llm.FunctionToolCall(name="get_balance", arguments="{}", call_id="c1")] if call else []
        return llm.ChatChunk(id="x", delta=llm.ChoiceDelta(role="assistant", content=content, tool_calls=calls))

    async def run(chunks):
        async def stream():
            for c in chunks:
                yield c

        return [c async for c in drop_text_on_tool_turns(stream())]

    out = asyncio.run(run([chunk("Sure, "), "let me check.", chunk(call=True)]))
    assert len(out) == 1 and out[0].delta.tool_calls and not out[0].delta.content
    out = asyncio.run(run([chunk("I can help with "), "your balance."]))
    assert [c if isinstance(c, str) else c.delta.content for c in out] == ["I can help with ", "your balance."]
