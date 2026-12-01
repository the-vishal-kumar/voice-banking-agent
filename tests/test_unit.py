import asyncio
import datetime as dt
import hashlib
import json
import logging
import random
import sqlite3

import pytest

from voice_banking_agent import telemetry
from voice_banking_agent.corebank import faults
from voice_banking_agent.ops import uptime_provision
from voice_banking_agent.seed.generate import DEMO_CALLERS, Generator

AS_OF = dt.date(2026, 12, 1)


def digest(bank) -> str:
    return hashlib.sha256(repr(vars(bank)).encode()).hexdigest()


def test_seed_is_deterministic():
    assert digest(Generator(42, AS_OF).build()) == digest(Generator(42, AS_OF).build())
    assert digest(Generator(42, AS_OF).build()) != digest(Generator(7, AS_OF).build())


def test_demo_callers_and_their_scenarios():
    bank = Generator(42, AS_OF).build()
    by_phone = {c[3]: c for c in bank.customers}
    for name, phone, dob, *_ in DEMO_CALLERS:
        c = by_phone[phone]
        assert (c[2], c[4].isoformat(), c[12]) == (name, dob, True)
    assert by_phone["+915000000006"][10] == "locked"
    assert by_phone["+915000000007"][8] == "expired"
    # Rohan's duplicate Swiggy charge: two identical rows at the same instant
    rohan_account = next(a[0] for a in bank.accounts if a[1] == by_phone["+915000000003"][0])
    swiggy = [t for t in bank.transactions if t[1] == rohan_account and t[4] == -642]
    assert len(swiggy) == 2 and swiggy[0][3] == swiggy[1][3]
    # Arjun's card has suspicious spends; every phone is in the unallocated +91 5 range
    assert any(t[8] for t in bank.transactions)
    assert all(c[3].startswith("+915") for c in bank.customers)


def test_no_negative_balances_and_unique_numbers():
    bank = Generator(42, AS_OF).build()
    assert all(a[6] >= 0 for a in bank.accounts)
    assert len({a[3] for a in bank.accounts}) == len(bank.accounts)
    assert len({c[3] for c in bank.customers}) == len(bank.customers)


def test_mask_hides_numbers_but_keeps_last4():
    assert telemetry.mask("account 50215711305548 ok") == "account XXXXXXXXXX5548 ok"
    assert telemetry.mask("call from +91 50000 00001") == "call from +XXXXXXXX0001"
    assert telemetry.mask("born 1990-04-12") == "born XXXX-XX-XX"
    assert telemetry.mask("ticket GBT-2612-001000, customer GB0000042") == "ticket GBT-2612-001000, customer GB0000042"


def test_json_log_line_masks_fields(capsys):
    telemetry.setup("test")
    telemetry.call_id.set("call-1")
    telemetry.log(logging.getLogger("t"), logging.INFO, "verify", phone="+915000000001", customer_id=1)
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["call_id"] == "call-1" and line["phone"] == "+XXXXXXXX0001" and line["customer_id"] == 1


def test_faults():
    faults.clear()
    faults.set_fault(faults.Fault(target="cards", error_rate=1.0))
    assert asyncio.run(faults.apply("/v1/customers/1/cards", random.Random(1))) == 503
    assert asyncio.run(faults.apply("/v1/customers/1/loans", random.Random(1))) is None
    faults.set_fault(faults.Fault(target="*", latency_ms=50))
    start = asyncio.run(_timed("/v1/customers/1/loans"))
    assert start >= 0.05
    faults.clear()
    assert faults.active() == []


async def _timed(path):
    loop = asyncio.get_running_loop()
    t = loop.time()
    await faults.apply(path)
    return loop.time() - t


def test_uptime_provision_twice_leaves_no_duplicates(tmp_path):
    db_path = tmp_path / "kuma.db"
    db = sqlite3.connect(db_path)
    db.executescript(
        """
        CREATE TABLE status_page (id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
            icon TEXT NOT NULL, theme TEXT NOT NULL, published BOOLEAN NOT NULL DEFAULT 1);
        CREATE TABLE "group" (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            public BOOLEAN NOT NULL DEFAULT 0, weight INTEGER NOT NULL DEFAULT 1000, status_page_id INTEGER);
        CREATE TABLE monitor (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, active BOOLEAN NOT NULL DEFAULT 1,
            user_id INTEGER, interval INTEGER NOT NULL DEFAULT 20, url TEXT, type TEXT,
            maxretries INTEGER NOT NULL DEFAULT 0,
            accepted_statuscodes_json TEXT NOT NULL DEFAULT '["200-299"]', retry_interval INTEGER NOT NULL DEFAULT 0,
            method TEXT NOT NULL DEFAULT 'GET', timeout DOUBLE NOT NULL DEFAULT 0);
        CREATE TABLE monitor_group (id INTEGER PRIMARY KEY AUTOINCREMENT, monitor_id INTEGER NOT NULL,
            group_id INTEGER NOT NULL, weight INTEGER NOT NULL DEFAULT 1000);
        INSERT INTO monitor (name, url) VALUES ('Grafana', 'http://stale'), ('Mine', 'http://keep');
        """
    )
    db.commit()
    db.close()
    env = {"UPTIME_URL_GRAFANA": "https://grafana.example/api/health"}

    def counts():
        with sqlite3.connect(db_path) as c:
            return [
                c.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]  # noqa: S608
                for t in ("status_page", "group", "monitor", "monitor_group")
            ]

    uptime_provision.provision(str(db_path), env)
    assert counts() == [1, 1, 6, 5]  # 5 ours + the unrelated "Mine"
    uptime_provision.provision(str(db_path), env)
    assert counts() == [1, 1, 6, 5]
    with sqlite3.connect(db_path) as c:
        assert c.execute("SELECT url FROM monitor WHERE name='Grafana'").fetchall() == [(env["UPTIME_URL_GRAFANA"],)]
        assert c.execute("SELECT url FROM monitor WHERE name='Web health'").fetchone() == ("http://web:8200/healthz",)

    with sqlite3.connect(db_path) as c:
        c.execute("ALTER TABLE monitor DROP COLUMN timeout")
    with pytest.raises(SystemExit, match="'timeout'"):
        uptime_provision.provision(str(db_path), env)
