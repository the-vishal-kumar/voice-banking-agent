"""Check the public Kuma status page: the 5 monitors are listed and each last heartbeat is up (status 1).

Usage: python -m voice_banking_agent.ops.uptime_check [base_url]   (default http://localhost:3311)
Retries every 15 s for up to 3 minutes; exit code 1 if it never passes.
"""

import json
import sys
import time
import urllib.request

from voice_banking_agent.ops.uptime_provision import MONITORS, SLUG

RETRY_S, LIMIT_S = 15, 180


def get(base: str, path: str) -> dict:
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:  # noqa: S310
        return json.load(r)


def problems(base: str) -> list[str]:
    page = get(base, f"/api/status-page/{SLUG}")
    found = {m["id"]: m["name"] for g in page.get("publicGroupList", []) for m in g.get("monitorList", [])}
    out = [f"monitor not listed: {n}" for n in MONITORS if n not in found.values()]
    beats = get(base, f"/api/status-page/heartbeat/{SLUG}").get("heartbeatList", {})
    for mid, name in found.items():
        last = (beats.get(str(mid)) or [None])[-1]
        if last is None:
            out.append(f"no heartbeat yet: {name}")
        elif last.get("status") != 1:
            out.append(f"not up (status {last.get('status')}): {name}")
    return out


def main(base: str) -> int:
    base = base.rstrip("/")
    deadline = time.monotonic() + LIMIT_S
    while True:
        try:
            bad = problems(base)
        except (OSError, ValueError, KeyError) as e:  # not reachable / not JSON yet
            bad = [f"{type(e).__name__}: {e}"]
        if not bad:
            print(f"uptime_check: ok, {len(MONITORS)} monitors up at {base}")
            return 0
        print(f"uptime_check: {'; '.join(bad)}", file=sys.stderr)
        if time.monotonic() + RETRY_S > deadline:
            return 1
        time.sleep(RETRY_S)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:3311"))
