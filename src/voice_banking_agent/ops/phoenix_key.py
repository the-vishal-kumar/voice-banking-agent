"""Create Alloy's Phoenix ingest key: `make phoenix-key` (run by `make up` when the key is missing;
`make phoenix-key ROTATE=1` replaces it).

Uses PHOENIX_ADMIN_SECRET to delete any earlier key of the same name and create a fresh system API key that
expires after EXPIRY_DAYS. The key goes to stdout for the make target to store in .env; the only other output
is one JSON line on stderr with the key's name and times, never the key. Stdlib only.
"""

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

KEY_NAME = "alloy-ingest"
EXPIRY_DAYS = 365
# the admin secret only ever goes to Phoenix itself: on the project network, or published on this host
ALLOWED_HOSTS = {"phoenix", "127.0.0.1", "localhost"}


def check_url(url: str) -> str:
    """The URL, if it is Phoenix's internal endpoint (http, an allowed host, port 6006); else exit."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "http" or u.hostname not in ALLOWED_HOSTS or u.port != 6006 or u.path not in ("", "/"):
        raise SystemExit("phoenix_key: PHOENIX_URL must be http://phoenix:6006 (or 127.0.0.1/localhost:6006)")
    return f"http://{u.hostname}:6006"


def _graphql(base: str, secret: str, query: str, variables: dict | None = None) -> dict:
    req = urllib.request.Request(  # noqa: S310 (check_url allows only http to Phoenix's internal address)
        f"{base}/graphql",
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"content-type": "application/json", "authorization": f"Bearer {secret}"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
        data = json.load(resp)
    if data.get("errors"):
        raise SystemExit(f"phoenix_key: Phoenix refused: {data['errors'][0].get('message', 'error')}")
    return data["data"]


def _wait(base: str, seconds: float = 90) -> None:
    """Phoenix may still be starting when `make up` gets here."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with urllib.request.urlopen(f"{base}/healthz", timeout=5):  # noqa: S310
                return
        except (urllib.error.URLError, OSError):
            if time.monotonic() > deadline:
                raise SystemExit("phoenix_key: Phoenix did not answer") from None
            time.sleep(3)


def rotate(base: str, secret: str, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.UTC)
    keys = _graphql(base, secret, "{ systemApiKeys { id name } }")["systemApiKeys"]
    old = [k["id"] for k in keys if k["name"] == KEY_NAME]
    for key_id in old:
        _graphql(
            base,
            secret,
            "mutation($input: DeleteApiKeyInput!) { deleteSystemApiKey(input: $input) { __typename } }",
            {"input": {"id": key_id}},
        )
    expires = now + dt.timedelta(days=EXPIRY_DAYS)
    created = _graphql(
        base,
        secret,
        "mutation($input: CreateApiKeyInput!) { createSystemApiKey(input: $input) { jwt } }",
        {"input": {"name": KEY_NAME, "description": "Alloy delivers LLM spans", "expiresAt": expires.isoformat()}},
    )["createSystemApiKey"]["jwt"]
    msg = "phoenix ingest key rotated" if old else "phoenix ingest key created"
    line = {
        "ts": now.isoformat(timespec="seconds"),
        "msg": msg,
        "name": KEY_NAME,
        "expires": expires.date().isoformat(),
    }
    sys.stderr.write(json.dumps(line) + "\n")
    return created


def main() -> None:
    base = check_url(os.environ.get("PHOENIX_URL", "http://phoenix:6006"))
    secret = os.environ.get("PHOENIX_ADMIN_SECRET", "")
    if not secret:
        raise SystemExit("phoenix_key: PHOENIX_ADMIN_SECRET is not set")
    _wait(base)
    sys.stdout.write(rotate(base, secret))


if __name__ == "__main__":
    main()
