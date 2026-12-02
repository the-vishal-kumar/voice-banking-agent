import asyncio
import os
import re
import subprocess
import sys
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from livekit import api
from opentelemetry import trace
from opentelemetry.context import Context

from voice_banking_agent import telemetry
from voice_banking_agent.agent import bank as bank_mod
from voice_banking_agent.agent import main as agent_main
from voice_banking_agent.agent import metrics, pricing
from voice_banking_agent.agent.auth import Call, State
from voice_banking_agent.agent.bank import BankError
from voice_banking_agent.agent.main import TOOLS, drop_text_on_tool_turns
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
    # through hear(), the path a spoken date takes: the third wrong date is checked and locks, never a handoff.
    # After the first mismatch each new date is read back and sent only on a yes (M8, S1).
    assert "two attempts left" in run(call.hear("the first of January, nineteen ninety one"))
    assert call.state is State.UNVERIFIED
    assert run(call.hear("2nd Jan 1991")) == LINES["dob_confirm"].format(
        heard_date="the second of January, nineteen ninety-one"
    )
    assert "one attempt left" in run(call.hear("yes"))
    assert call.state is State.UNVERIFIED
    assert run(call.hear("January 3 1991")).startswith("I heard the third of January")
    assert run(call.hear("yes, that's right")) == LINES["locked"]
    assert call.state is State.LOCKED
    assert stub.calls[1:] == [("verify", 7, "1991-01-01"), ("verify", 7, "1991-01-02"), ("verify", 7, "1991-01-03")]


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
    call.turn += 1  # the caller tries again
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
        "Handoff reason: request. Identity: not verified. Language: en. Asked about: nothing yet. "
        "Done on this call: nothing. Still open: nothing. Failed turns: 0.",
    )


def test_handoff_failure_keeps_state():
    call, _ = started(handoff=[BankError(500, "handoff")])
    assert run(call.request_human()) == LINES["bank_down"]
    assert call.state is State.UNVERIFIED


@pytest.mark.parametrize("state", [None, State.UNKNOWN, State.UNVERIFIED, State.HANDED_OFF])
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


def test_every_tool_declared_in_every_state():
    # a tool left out of the request made Groq refuse the reply when the model called it: declare all, gate in code
    assert len(TOOLS) == 9  # the exact list is checked in test_banking.py (A1)
    assert {t.info.name for t in agent_main.Vaani().tools} == {t.info.name for t in TOOLS}


# --- web --------------------------------------------------------------------------------------------------

AARAV = "+915000000001"


def test_callers_first_is_aarav():
    callers = TestClient(app).get("/callers").json()
    assert len(callers) == 10
    assert callers[0]["name"] == "Aarav Sharma" and callers[0]["phone"] == AARAV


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


# --- observability: metrics across processes, outcome, cost, privacy, trace propagation -------------------

U1_SCRIPT = """
import multiprocessing as mp, sys

def child():
    from voice_banking_agent.agent import metrics
    metrics.calls.labels("resolved").inc()

if __name__ == "__main__":
    ctx = mp.get_context("spawn")
    for _ in range(2):
        p = ctx.Process(target=child)
        p.start()
        p.join()
        assert p.exitcode == 0
    from prometheus_client import CollectorRegistry, generate_latest, multiprocess
    reg = CollectorRegistry()
    multiprocess.MultiProcessCollector(reg)
    sys.stdout.write(generate_latest(reg).decode())
"""


def test_u1_counters_add_up_across_finished_processes(tmp_path):
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path)}
    script = tmp_path.parent / f"{tmp_path.name}-u1.py"
    script.write_text(U1_SCRIPT)
    cmd = [sys.executable, str(script)]
    out = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True).stdout  # noqa: S603
    values = dict(re.findall(r'^voice_calls_total\{outcome="(\w+)"\} (\S+)$', out, re.M))
    assert float(values.pop("resolved")) == 2
    assert sorted(values) == sorted(o for o in metrics.OUTCOMES if o != "resolved")  # zero-init: all present
    assert all(float(v) == 0 for v in values.values())
    assert "pid" not in out


@pytest.mark.parametrize(
    "setup, outcome",
    [
        (lambda c: setattr(c, "state", State.HANDED_OFF), "handed_off"),
        (lambda c: (setattr(c, "state", State.VERIFIED), setattr(c, "resolved", True)), "resolved"),
        (lambda c: (setattr(c, "state", State.VERIFIED), setattr(c, "bank_error", True)), "bank_down"),
        (lambda c: setattr(c, "state", State.LOCKED), "locked"),
        (lambda c: setattr(c, "state", State.UNKNOWN), "unknown_caller"),
        (lambda c: setattr(c, "state", State.UNVERIFIED), "abandoned"),
        (lambda c: setattr(c, "state", State.VERIFIED), "abandoned"),
        (lambda c: None, "abandoned"),  # hung up before the greeting
    ],
)
def test_u2_outcome(setup, outcome):
    call = Call(None, "call-x")
    setup(call)
    assert call.outcome() == outcome


def test_u2_flags_set_by_the_call_steps():
    call, _ = started(verify=[OK], accounts=[[SALARY]])
    run(call.verify_dob("1990-04-12"))
    run(call.balance())
    assert call.outcome() == "resolved"
    call, _ = started(verify=[BankError(500, "verify")])
    run(call.verify_dob("1990-04-12"))
    assert call.outcome() == "bank_down"


def test_u3_cost():
    usage = [
        {"kind": "stt", "provider": "deepgram", "model": "nova-3", "seconds": 60},
        {"kind": "tts", "provider": "deepgram", "model": "aura-2-pandora-en", "characters": 1000},
        {
            "kind": "llm",
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "input_uncached": 1_000_000,
            "input_cached": 1_000_000,
            "output": 1_000_000,
        },
    ]
    cost = pricing.call_cost(usage)
    assert cost == pytest.approx({"stt": 0.0048, "tts": 0.030, "llm": 0.33 + 0.165 + 0.71})
    unknown = [{"kind": "stt", "provider": "deepgram", "model": "nova-9", "seconds": 60}]
    assert pricing.call_cost(unknown) == {"stt": 0, "tts": 0, "llm": 0}


DOB, PHONE = "1990-04-12", "+919876543210"
ALLOWED = {
    "llm.request": {
        "openinference.span.kind",
        "llm.system",
        "llm.provider",
        "llm.model_name",
        "llm.token_count.prompt",
        "llm.token_count.completion",
        "llm.token_count.total",
        "llm.token_count.prompt_details.cache_read",
        "llm.invocation_parameters",
        "llm.prompt_template.version",
        "vba.tool_names",
        "vba.tool_call",
        "vba.ttft_ms",
        "vba.cancelled",
        "call_id",
        "error.type",
    },
    "voice.turn": {"call_id", "source", "stt_final_ms", "llm_ttft_ms", "tts_ttfb_ms", "e2e_ms"},
    "corebank": {"call_id", "server.address", "http.status_code"},
}


@pytest.fixture
def spans(monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    monkeypatch.setattr(agent_main, "_tracer", tracer)
    monkeypatch.setattr(bank_mod, "_tracer", tracer)
    monkeypatch.setattr(telemetry, "process_call_span", None)
    root = tracer.start_span("voice.call", context=Context())
    monkeypatch.setattr(telemetry, "process_call_span", root)
    yield exporter, root
    root.end()


def _bank_with(handler, monkeypatch):
    import functools

    import httpx

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bank_mod.httpx, "AsyncClient", functools.partial(httpx.AsyncClient, transport=transport))
    return bank_mod.Bank("call-x", base_url="http://bank", token="t")  # noqa: S106


def test_u4_spans_carry_no_caller_content(spans, monkeypatch):
    import httpx
    from livekit.agents import llm

    exporter, root = spans

    class Adapter:
        provider, model = "api.groq.com", "openai/gpt-oss-120b"

    def chunk(content=None, call=False, usage=None):
        calls = [llm.FunctionToolCall(name="verify_date_of_birth", arguments=f'{{"d":"{DOB}"}}', call_id="c")]
        return llm.ChatChunk(
            id="x",
            delta=llm.ChoiceDelta(role="assistant", content=content, tool_calls=calls if call else []),
            usage=usage,
        )

    async def stream():
        yield chunk(f"Your date of birth is {DOB}, phone {PHONE}. ")
        yield chunk(call=True)
        yield chunk(usage=llm.CompletionUsage(completion_tokens=5, prompt_tokens=100, total_tokens=105))

    async def go():
        [c async for c in drop_text_on_tool_turns(stream(), Adapter())]
        b = _bank_with(lambda r: httpx.Response(200, json={"ok": PHONE}), monkeypatch)
        await b.lookup(PHONE)
        await b.verify(7, DOB)
        await b.aclose()

    run(go())
    agent_main.record_turn("llm", {"stt_final": 0.2, "e2e": 0.9, "end_of_turn": 0.1}, {"turns": 0, "llm_turns": 0})
    got = exporter.get_finished_spans()
    assert {s.name for s in got} == {"llm.request", "corebank.lookup", "corebank.verify", "voice.turn"}
    for s in got:
        allowed = ALLOWED["corebank" if s.name.startswith("corebank.") else s.name]
        assert set(s.attributes) <= allowed, s.name
        assert not any(DOB in str(v) or PHONE in str(v) for v in s.attributes.values()), s.name
        for text in [s.status.description or "", *(f"{e.name} {dict(e.attributes or {})}" for e in s.events)]:
            assert DOB not in text and PHONE not in text, s.name  # events and status, not only attributes
        assert s.parent is not None and s.parent.span_id == root.get_span_context().span_id, s.name
        assert s.context.trace_id == root.get_span_context().trace_id
    turn = next(s for s in got if s.name == "voice.turn")
    assert turn.attributes["e2e_ms"] == 900 and isinstance(turn.attributes["e2e_ms"], int)  # TraceQL `> 1800`
    llm_span = next(s for s in got if s.name == "llm.request")
    assert llm_span.attributes["vba.tool_names"] == "verify_date_of_birth"
    assert llm_span.attributes["llm.provider"] == "groq"
    assert llm_span.attributes["llm.token_count.prompt"] == 100
    turn = next(s for s in got if s.name == "voice.turn")
    assert turn.end_time - turn.start_time == pytest.approx(0.9e9, rel=0.01)  # back-dated to its real width


def test_u6_corebank_client_span_sends_traceparent(spans, monkeypatch):
    import httpx

    exporter, root = spans
    seen = []

    def handler(request):
        seen.append(request.headers.get("traceparent"))
        return httpx.Response(200, json={})

    async def go():
        b = _bank_with(handler, monkeypatch)
        await b.accounts(7, "sess")
        await b.aclose()

    run(go())
    (client,) = exporter.get_finished_spans()
    assert client.kind == trace.SpanKind.CLIENT
    ctx = client.context
    assert [h.split("-")[1:3] for h in seen] == [[f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"]]  # this span


def test_root_span_has_no_parent_even_inside_another_span():
    from opentelemetry.sdk.trace import TracerProvider

    tracer = TracerProvider().get_tracer("t")
    with tracer.start_as_current_span("framework"):
        root = tracer.start_span("voice.call", context=trace.set_span_in_context(trace.INVALID_SPAN))
    assert root.parent is None


# --- date of birth in code (no LLM) --------------------------------------------------------------------------

MISS = {"verified": False, "locked": False, "attempts_left": 2}


def test_hear_verifies_a_spoken_date_in_code():
    call, stub = started(verify=[OK])
    assert run(call.hear("the first of January, two thousand")) == LINES["verified"].format(first_name="Aarav")
    assert stub.calls[1] == ("verify", 7, "2000-01-01")


@pytest.mark.parametrize("text", ["can I check my balance", "I want to talk to someone", "my date of birth is", ""])
def test_hear_without_a_date_leaves_it_to_the_llm(text):
    call, stub = started(verify=[OK])
    assert run(call.hear(text)) is None
    assert [c[0] for c in stub.calls] == ["lookup"]


def test_hear_partial_date_asks_for_the_rest_then_joins_the_turns():
    call, stub = started(verify=[OK])
    assert run(call.hear("the twelfth of April")) == LINES["dob_year"]
    assert run(call.hear("nineteen ninety")) == LINES["verified"].format(first_name="Aarav")
    assert stub.calls[1:] == [("verify", 7, "1990-04-12")]
    call, stub = started(verify=[OK])
    assert run(call.hear("nineteen ninety")) == LINES["dob_partial"]
    assert [c[0] for c in stub.calls] == ["lookup"]


def test_same_date_twice_is_one_attempt():
    # one utterance split into two caller turns, or a repeat: the bank sees the date once
    call, stub = started(verify=[MISS, OK])
    first = run(call.hear("1st Jan 1991"))
    assert "two attempts left" in first
    assert run(call.hear("1st Jan 1991")) == first
    assert [c[0] for c in stub.calls] == ["lookup", "verify"]


def test_one_verify_per_caller_turn():
    call, stub = started(verify=[MISS, OK])
    call.turn += 1
    assert "two attempts left" in run(call.verify_dob("1991-01-01"))
    assert run(call.verify_dob("1990-04-12")) == ""  # a second date in the same turn waits
    assert [c[0] for c in stub.calls] == ["lookup", "verify"]
    call.turn += 1
    assert run(call.verify_dob("1990-04-12")).startswith("I heard")  # read back before the next attempt
    assert run(call.hear("yes")) == LINES["verified"].format(first_name="Aarav")


def test_same_date_in_flight_across_turns_reaches_the_bank_once():
    call, stub = started(verify=[MISS])
    quick = stub.verify

    async def slow_verify(customer_id, dob):
        await asyncio.sleep(0.05)  # still at the bank when the next turn arrives
        return await quick(customer_id, dob)

    stub.verify = slow_verify

    async def two_turns():
        first = asyncio.create_task(call.verify_dob("1991-01-01"))
        await asyncio.sleep(0)
        call.turn += 1  # the next caller turn arrives while the first check is at the bank
        return await asyncio.gather(first, call.verify_dob("1991-01-01"))

    run(two_turns())
    assert [c[0] for c in stub.calls] == ["lookup", "verify"]


def test_concurrent_verifies_in_one_turn_reach_the_bank_once():
    call, stub = started(verify=[MISS])

    async def both():
        return await asyncio.gather(call.verify_dob("1991-01-01"), call.verify_dob("1991-01-02"))

    run(both())
    assert [c[0] for c in stub.calls] == ["lookup", "verify"]


def test_locked_and_handed_off_tools_answer_without_the_bank():
    call, stub = started(handoff=[{"ticket_no": "GBT-2612-000123"}])
    call.state = State.LOCKED
    assert run(call.hear("1st Jan 1991")) is None  # locked: no code path, the LLM offers a colleague
    assert run(call.verify_dob("1991-01-01")) == LINES["still_locked"]
    assert run(call.balance()) == LINES["still_locked"]
    line = run(call.request_human())
    assert call.state is State.HANDED_OFF
    for again in (call.request_human(), call.verify_dob("1991-01-01"), call.balance()):
        assert run(again) == line
    assert [c[0] for c in stub.calls] == ["lookup", "handoff"]


# --- a model's bad tool call is not a provider failure -------------------------------------------------------

GROQ_REFUSAL = (
    "Tool call validation failed: tool call validation failed: attempted to call tool 'verify_date_of_birth' "
    "which was not in request.tools"
)


def _sample(counter, *labels):
    return counter.labels(*labels)._value.get()


def test_tool_validation_error_counts_no_failure_and_no_fallback(monkeypatch):
    from livekit.agents import APIConnectionError, APIError
    from livekit.agents.llm import LLMError
    from livekit.agents.llm.fallback_adapter import AvailabilityChangedEvent

    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    adapter = agent_main._build_llm()
    groq = adapter._llm_instances[0]
    err = APIConnectionError("Connection error.")
    err.__cause__ = APIError(GROQ_REFUSAL)
    assert agent_main.is_model_error(err)
    before = (_sample(metrics.provider_requests, "groq", "llm", "other_error"), _sample(metrics.llm_fallback, "groq"))
    groq.emit("error", LLMError(timestamp=0, label="groq", error=err, recoverable=False))
    adapter.emit("llm_availability_changed", AvailabilityChangedEvent(llm=groq, available=False))
    adapter.emit("llm_availability_changed", AvailabilityChangedEvent(llm=groq, available=True))
    assert (
        _sample(metrics.provider_requests, "groq", "llm", "other_error"),
        _sample(metrics.llm_fallback, "groq"),
    ) == before
    # a model error with no availability event after it must not hide the next real outage
    groq.emit("error", LLMError(timestamp=0, label="groq", error=err, recoverable=False))
    # a real outage still counts
    outage = APIConnectionError("Connection error.")
    assert not agent_main.is_model_error(outage)
    groq.emit("error", LLMError(timestamp=0, label="groq", error=outage, recoverable=False))
    adapter.emit("llm_availability_changed", AvailabilityChangedEvent(llm=groq, available=False))
    assert _sample(metrics.provider_requests, "groq", "llm", "other_error") == before[0] + 1
    assert _sample(metrics.llm_fallback, "groq") == before[1] + 1


def test_half_a_date_waits_for_the_rest_while_the_caller_speaks(monkeypatch):
    from livekit.agents import StopResponse

    said = []

    class Session:
        user_state = "speaking"
        _activity = None

        def say(self, line):
            said.append(line)

    session = Session()
    monkeypatch.setattr(agent_main.Vaani, "session", property(lambda self: session))
    vaani = agent_main.Vaani()
    msg = type("Msg", (), {"text_content": "the twelfth of April"})()
    session.userdata, stub = started(verify=[OK])
    with pytest.raises(StopResponse):
        run(vaani.on_user_turn_completed(None, msg))
    assert said == []  # still speaking: the next turn carries the year
    msg.text_content = "nineteen ninety"
    session.user_state = "listening"
    with pytest.raises(StopResponse):
        run(vaani.on_user_turn_completed(None, msg))
    assert said == [LINES["verified"].format(first_name="Aarav")]
    assert stub.calls[1:] == [("verify", 7, "1990-04-12")]
    session.userdata, _ = started(verify=[OK])  # a pause, then nothing more: ask for the year
    msg.text_content = "the twelfth of April"
    with pytest.raises(StopResponse):
        run(vaani.on_user_turn_completed(None, msg))
    assert said[-1] == LINES["dob_year"]


def test_finalise_only_in_quiet_every_half_second(monkeypatch):
    """Speech-to-text is finalised while the line is quiet (never mid-word), every half second."""
    from types import SimpleNamespace

    from livekit import rtc
    from livekit.agents.voice.audio_recognition import _STTPipelineContextVar

    clock = {"t": 0.0}
    monkeypatch.setattr(agent_main.time, "monotonic", lambda: clock["t"])
    flushes: list[float] = []
    stream = SimpleNamespace(flush=lambda: flushes.append(clock["t"]))
    _STTPipelineContextVar.set(SimpleNamespace(_recognize_stream=stream))
    session = SimpleNamespace(user_state="listening", userdata=SimpleNamespace(finalised=0))

    def frame(level: int) -> rtc.AudioFrame:
        import array

        return rtc.AudioFrame(array.array("h", [level] * 160).tobytes(), 16000, 1, 160)  # 10 ms

    # 1 s speech, 2 s quiet, 1 s speech (VAD says speaking), 0.5 s quiet
    plan = [(8000, "speaking")] * 100 + [(50, "listening")] * 200 + [(8000, "speaking")] * 100
    plan += [(50, "listening")] * 50

    async def audio():
        for level, state in plan:
            session.user_state = state
            yield frame(level)
            clock["t"] += 0.01

    async def run():
        return [f async for f in agent_main._finalise_in_quiet(audio(), session)]

    assert len(asyncio.run(run())) == len(plan)  # every frame passes through
    # quiet from 1.0 s: finalise at 1.3 s, then every 0.5 s; none during speech; again 0.3 s into the next quiet
    assert [round(t, 1) for t in flushes] == [1.3, 1.8, 2.3, 2.8, 4.3]
    assert session.userdata.finalised == 5


def test_finalise_counts_line_noise_before_the_first_word_as_quiet(monkeypatch):
    """Before the caller has said anything, a noisy line (peaks to 350, about -40 dBFS) is still quiet."""
    from types import SimpleNamespace

    from livekit import rtc
    from livekit.agents.voice.audio_recognition import _STTPipelineContextVar

    clock = {"t": 0.0}
    monkeypatch.setattr(agent_main.time, "monotonic", lambda: clock["t"])
    flushes: list[float] = []
    _STTPipelineContextVar.set(SimpleNamespace(_recognize_stream=SimpleNamespace(flush=lambda: flushes.append(1))))
    session = SimpleNamespace(user_state="listening", userdata=SimpleNamespace(finalised=0))

    async def audio():
        import array
        import random

        for _ in range(110):  # 1.1 s of noise
            yield rtc.AudioFrame(
                array.array("h", [random.randint(-150, 150) for _ in range(160)]).tobytes(), 16000, 1, 160
            )
            clock["t"] += 0.01

    async def run():
        return [f async for f in agent_main._finalise_in_quiet(audio(), session)]

    asyncio.run(run())
    assert len(flushes) == 2  # at 0.3 s and about 0.8 s


def test_speech_to_text_stream_counted_once():
    """Usage reports every few seconds and at each finalise are one Deepgram request, not many."""
    from types import SimpleNamespace

    from livekit.agents import utils

    stt = utils.EventEmitter()
    agent_main._watch_speech(stt, "stt")
    counter = metrics.provider_requests.labels("deepgram", "stt", "ok")
    before = counter._value.get()
    for rid in ("a", "a", "a", "b"):
        stt.emit("metrics_collected", SimpleNamespace(request_id=rid))
    assert counter._value.get() - before == 2


def test_finalise_counts_quiet_in_audio_time_not_wall_clock(monkeypatch):
    """A stall in the audio path (a degraded link) is not quiet: a 0.1 s pause between words that arrives over
    1.5 s of wall clock must not finalise and cut the sentence."""
    from types import SimpleNamespace

    from livekit import rtc
    from livekit.agents.voice.audio_recognition import _STTPipelineContextVar

    clock = {"t": 0.0}
    monkeypatch.setattr(agent_main.time, "monotonic", lambda: clock["t"])
    flushes: list[float] = []
    _STTPipelineContextVar.set(SimpleNamespace(_recognize_stream=SimpleNamespace(flush=lambda: flushes.append(1))))
    session = SimpleNamespace(user_state="listening", userdata=SimpleNamespace(finalised=0))

    def frame(level: int) -> rtc.AudioFrame:
        import array

        return rtc.AudioFrame(array.array("h", [level] * 160).tobytes(), 16000, 1, 160)  # 10 ms

    async def audio():
        for i in range(120):  # "the twelfth of April, | nineteen ninety": speech, a 0.1 s pause, speech
            pause = 50 <= i < 60
            yield frame(50 if pause else 8000)
            clock["t"] += 0.15 if pause else 0.01  # the pause's frames arrive late: 1.5 s of wall clock

    async def run():
        return [f async for f in agent_main._finalise_in_quiet(audio(), session)]

    assert len(asyncio.run(run())) == 120
    assert flushes == []
