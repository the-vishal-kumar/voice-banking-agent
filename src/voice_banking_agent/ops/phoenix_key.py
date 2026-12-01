"""Create Phoenix's ingest key for Alloy: `make phoenix-key` (run once; `make up` runs it when the key is missing).

Uses PHOENIX_ADMIN_SECRET (which only this one-shot and Phoenix itself see) to create a system API key and writes
the key to stdout for the make target to append to .env. Nothing else is printed, so the key never reaches a
terminal or a log. Stdlib only.
"""

import json
import os
import sys
import urllib.request

MUTATION = "mutation($input: CreateApiKeyInput!) { createSystemApiKey(input: $input) { jwt } }"  # noqa: S105


def create_key(base_url: str, admin_secret: str) -> str:
    body = json.dumps(
        {
            "query": MUTATION,
            "variables": {"input": {"name": "alloy-ingest", "description": "Alloy delivers LLM spans"}},
        }
    ).encode()
    req = urllib.request.Request(  # noqa: S310 (fixed internal URL)
        f"{base_url}/graphql",
        data=body,
        headers={"content-type": "application/json", "authorization": f"Bearer {admin_secret}"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
        data = json.load(resp)
    if data.get("errors"):
        raise SystemExit(f"phoenix_key: Phoenix refused: {data['errors'][0].get('message', 'error')}")
    return data["data"]["createSystemApiKey"]["jwt"]


def main() -> None:
    secret = os.environ.get("PHOENIX_ADMIN_SECRET", "")
    if not secret:
        raise SystemExit("phoenix_key: PHOENIX_ADMIN_SECRET is not set")
    sys.stdout.write(create_key(os.environ.get("PHOENIX_URL", "http://phoenix:6006"), secret))


if __name__ == "__main__":
    main()
