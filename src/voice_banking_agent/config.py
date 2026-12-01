"""Startup checks shared by every service."""

import os

# The values shipped in .env.example. A test keeps this in step with that file.
EXAMPLE_SECRETS = {
    "LIVEKIT_API_KEY": "voice-banking-agent-local",
    "LIVEKIT_API_SECRET": "local-livekit-api-secret-change-in-production",
    "CORE_BANK_TOKEN": "local-core-bank-token",
    "ADMIN_TOKEN": "local-admin-token",
    "POSTGRES_PASSWORD": "voice-banking-agent-local",
    "GRAFANA_ADMIN_PASSWORD": "voice-banking-agent-local",
    "PHOENIX_SECRET": "local-phoenix-secret-change-in-production-1",
    "PHOENIX_ADMIN_SECRET": "local-phoenix-admin-secret-change-in-production-2",
}


def refuse_example_secrets() -> None:
    """In production, stop the process if a secret still has its .env.example value (names it, never shows it)."""
    if os.environ.get("ENV", "").strip().lower() != "production":
        return
    for name, example in EXAMPLE_SECRETS.items():
        if os.environ.get(name) == example:
            raise RuntimeError(f"{name} still has its .env.example value; set a real one (openssl rand -hex 24)")
