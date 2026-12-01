import asyncio
import contextvars
import json
import logging

import pytest

from voice_banking_agent import telemetry


def _line() -> str:
    """The call_id a log line gets in a context that never set the variable (the media library's threads)."""
    record = logging.LogRecord("t", logging.INFO, "f", 1, "m", None, None)
    return contextvars.Context().run(lambda: json.loads(telemetry.JsonFormatter().format(record)))["call_id"]


def _start(cid):
    return contextvars.Context().run(telemetry.start_call, cid)  # keep the variable out of the test's own context


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(telemetry, "process_call_id", "")


def test_start_then_clear():
    clear = _start("a")
    assert _line() == "a"
    asyncio.run(clear())
    assert _line() == ""


def test_next_call_never_sees_previous_id():
    asyncio.run(_start("a")())
    _start("b")
    assert _line() == "b"


def test_stale_clear_leaves_newer_call():
    stale = _start("a")
    _start("b")
    asyncio.run(stale())
    assert _line() == "b"
