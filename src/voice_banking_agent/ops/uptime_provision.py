"""Write the status page and monitors into Uptime Kuma's SQLite file (Kuma must be stopped).

Usage: python -m voice_banking_agent.ops.uptime_provision /data/kuma.db
Idempotent: our rows are deleted by name or slug and re-inserted in one transaction.
"""

import json
import os
import sqlite3
import sys

SLUG = "vaani"
GROUP = "Services"
# name -> (env var, local default)
MONITORS = {
    "Call page": ("UPTIME_URL_CALL_PAGE", "http://web:8200/"),
    "Web health": ("UPTIME_URL_WEB_HEALTH", "http://web:8200/healthz"),
    "Core bank health": ("UPTIME_URL_COREBANK_HEALTH", "http://corebank:8100/healthz"),
    "LiveKit signalling": ("UPTIME_URL_LIVEKIT", "http://livekit:7880/"),
    "Grafana": ("UPTIME_URL_GRAFANA", "http://grafana:3000/api/health"),
}
MONITOR_COLS = {
    "type": "http",
    "method": "GET",
    "active": 1,
    "user_id": None,
    "interval": 30,
    "retry_interval": 30,
    "maxretries": 1,
    "timeout": 10,
    "accepted_statuscodes_json": json.dumps(["200-299"]),
}
PAGE_COLS = {
    "slug": SLUG,
    "title": "Gyaan Bank phone banking status",
    "icon": "/icon.svg",
    "theme": "auto",
    "published": 1,
}
GROUP_COLS = {"name": GROUP, "public": 1}
LINK_COLS = ("monitor_id", "group_id")
NEEDED = {
    "status_page": [*PAGE_COLS, "id"],
    "group": [*GROUP_COLS, "status_page_id", "id"],
    "monitor": [*MONITOR_COLS, "name", "url", "id"],
    "monitor_group": [*LINK_COLS, "weight"],
}


def check_schema(db: sqlite3.Connection) -> None:
    for table, cols in NEEDED.items():
        have = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}  # noqa: S608
        if not have:
            raise SystemExit(f"uptime_provision: table {table!r} not found; is this a Kuma 2.5.13 kuma.db?")
        for col in cols:
            if col not in have:
                raise SystemExit(f"uptime_provision: table {table!r} has no column {col!r}; Kuma schema changed")


def insert(db: sqlite3.Connection, table: str, row: dict) -> int:
    cols = ",".join(f'"{c}"' for c in row)
    marks = ",".join("?" * len(row))
    return db.execute(f'INSERT INTO "{table}" ({cols}) VALUES ({marks})', list(row.values())).lastrowid  # noqa: S608


def provision(path: str, env: dict | None = None) -> None:
    env = os.environ if env is None else env
    db = sqlite3.connect(path, isolation_level=None)  # explicit BEGIN/COMMIT below
    try:
        check_schema(db)
        db.execute("BEGIN IMMEDIATE")
        try:
            names = list(MONITORS)
            marks = ",".join("?" * len(names))
            pages = [r[0] for r in db.execute("SELECT id FROM status_page WHERE slug = ?", (SLUG,))]
            ids = [r[0] for r in db.execute(f"SELECT id FROM monitor WHERE name IN ({marks})", names)]  # noqa: S608
            groups = [r[0] for p in pages for r in db.execute('SELECT id FROM "group" WHERE status_page_id = ?', (p,))]
            for sql, vals in [
                ("DELETE FROM monitor_group WHERE monitor_id = ?", ids),
                ("DELETE FROM monitor_group WHERE group_id = ?", groups),
                ('DELETE FROM "group" WHERE id = ?', groups),
                ("DELETE FROM monitor WHERE id = ?", ids),
                ("DELETE FROM status_page WHERE id = ?", pages),
            ]:
                db.executemany(sql, [(v,) for v in vals])
            page = insert(db, "status_page", PAGE_COLS)
            group = insert(db, "group", {**GROUP_COLS, "status_page_id": page})
            for weight, (name, (var, default)) in enumerate(MONITORS.items(), 1):
                url = env.get(var) or default
                mid = insert(db, "monitor", {**MONITOR_COLS, "name": name, "url": url})
                insert(db, "monitor_group", {"monitor_id": mid, "group_id": group, "weight": weight})
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m voice_banking_agent.ops.uptime_provision /path/to/kuma.db")
    provision(sys.argv[1])
    print(f"uptime_provision: {len(MONITORS)} monitors and status page '{SLUG}' written to {sys.argv[1]}")
