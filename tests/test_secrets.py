from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voice_banking_agent.config import EXAMPLE_SECRETS, refuse_example_secrets
from voice_banking_agent.web.app import app

FRESH = {name: f"fresh-{name.lower()}-0123456789abcdef0123456789abcdef" for name in EXAMPLE_SECRETS}


def _set(monkeypatch, env, values):
    monkeypatch.setenv("ENV", env)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_example_dict_matches_env_example():
    path = Path(__file__).parents[1] / ".env.example"  # the test image copies it; a missing file fails, not skips
    parsed = dict(line.split("=", 1) for line in path.read_text().splitlines() if line[:1].isupper() and "=" in line)
    assert EXAMPLE_SECRETS == {name: parsed[name] for name in EXAMPLE_SECRETS}


@pytest.mark.parametrize("name", EXAMPLE_SECRETS)
def test_production_refuses_each_example_value(monkeypatch, name):
    _set(monkeypatch, "production", FRESH | {name: EXAMPLE_SECRETS[name]})
    with pytest.raises(RuntimeError, match=name) as err:
        refuse_example_secrets()
    assert EXAMPLE_SECRETS[name] not in str(err.value)


def test_dev_accepts_example_values(monkeypatch):
    _set(monkeypatch, "dev", EXAMPLE_SECRETS)
    refuse_example_secrets()


def test_production_accepts_fresh_values(monkeypatch):
    _set(monkeypatch, "production", FRESH)
    refuse_example_secrets()


def test_favicon_is_empty_204():
    response = TestClient(app).get("/favicon.ico")
    assert response.status_code == 204
    assert response.content == b""


@pytest.mark.parametrize("env", ["Production", " PRODUCTION ", "production"])
def test_production_check_ignores_case_and_spaces(monkeypatch, env):
    monkeypatch.setenv("ENV", env)
    for name in EXAMPLE_SECRETS:
        monkeypatch.setenv(name, "fresh-" + name.lower() + "-0123456789abcdef0123456789")
    monkeypatch.setenv("CORE_BANK_TOKEN", EXAMPLE_SECRETS["CORE_BANK_TOKEN"])
    with pytest.raises(RuntimeError, match="CORE_BANK_TOKEN"):
        refuse_example_secrets()
