"""Web service: serves the call page and mints short-lived LiveKit tokens for the demo callers."""

import logging
import math
import os
import secrets
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from livekit import api
from opentelemetry import metrics
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel, ValidationError

from voice_banking_agent import telemetry
from voice_banking_agent.config import refuse_example_secrets
from voice_banking_agent.seed.generate import DEMO_CALLERS

refuse_example_secrets()
telemetry.setup("web")
log = logging.getLogger("web")


def _required(name: str, min_len: int) -> str:
    """Fail closed: no built-in fallback key, and a short secret stops the service at boot."""
    value = os.environ.get(name, "")
    if len(value) < min_len:
        raise RuntimeError(f"{name} must be set to at least {min_len} characters")
    return value


LIVEKIT_API_KEY = _required("LIVEKIT_API_KEY", 3)
LIVEKIT_API_SECRET = _required("LIVEKIT_API_SECRET", 32)
LIVEKIT_PUBLIC_URL = os.environ.get("LIVEKIT_PUBLIC_URL", "ws://localhost:7880")
# Everything the page loads is same-origin; the only other host it talks to is the LiveKit server
# (signalling over ws/wss, plus an http(s) check the client makes when a connection fails).
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self' blob:; "
    f"connect-src 'self' {LIVEKIT_PUBLIC_URL} {LIVEKIT_PUBLIC_URL.replace('ws', 'http', 1)}; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

app = FastAPI(title="Gyaan Bank call page")
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")

INDEX = Path(__file__).with_name("index.html")
PHONE_TO_CALLER = {phone: (i + 1, name) for i, (name, phone, *_) in enumerate(DEMO_CALLERS)}  # id = seed order

_meter = metrics.get_meter("voice_banking_agent.web")
_issued = _meter.create_counter("web_token_issued", description="Call tokens issued")
_rejected = _meter.create_counter("web_token_rejected", description="Token requests refused, by reason")

# Public-demo limits (ADR 0010). Known limit: in-process state, exact for one uvicorn process; a restart resets it.
# A second process or replica would need a shared store (Redis).
_hits: dict[str, deque[float]] = {}  # client IP -> monotonic times of tokens issued in the last 60 s
_daily = {"day": None, "n": 0}  # tokens issued on this Asia/Kolkata day, all IPs together
IST = timezone(timedelta(hours=5, minutes=30))  # no DST, and no tzdata needed in the slim image


class TokenRequest(BaseModel):
    phone: str
    code: str = ""


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name) or default)


def _reject(reason: str, status: int, detail: str, retry_after: int | None = None):
    _rejected.add(1, {"reason": reason})
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    raise HTTPException(status, detail, headers=headers)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=(), payment=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if request.headers.get("x-forwarded-proto") == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.get("/")
def index():
    return FileResponse(INDEX, media_type="text/html", headers={"Content-Security-Policy": CSP})


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)  # no icon: answer quietly instead of logging a 404 per page load


@app.get("/callers")
def callers():
    return [
        {"name": name, "phone": phone, "scenario": note, "language": language, "dob": dob}
        for name, phone, dob, language, _city, note in DEMO_CALLERS
    ]


@app.post("/token")
async def token(request: Request):
    # No await after the checks below, so check-then-count cannot interleave between requests.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        _reject("bad_request", 415, "send JSON")  # forces a CORS preflight, which fails cross-origin
    try:
        req = TokenRequest.model_validate_json(await request.body())
    except ValidationError:
        _reject("bad_request", 422, "invalid request")
    expected = os.environ.get("DEMO_ACCESS_CODE", "")
    if expected and not secrets.compare_digest(req.code.encode(), expected.encode()):
        _reject("access_code", 401, "access code required")
    caller = PHONE_TO_CALLER.get(req.phone)
    if caller is None:
        _reject("unknown_caller", 400, "unknown demo caller")
    customer_id, name = caller

    # Client IP: last X-Forwarded-For entry (set by nginx); none = host or container, exempt from the per-IP limit.
    ip = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
    if ip:
        now = time.monotonic()
        hits = _hits.setdefault(ip, deque())
        while hits and now - hits[0] >= 60:
            hits.popleft()
        if len(hits) >= _int_env("DEMO_TOKENS_PER_MIN_PER_IP", 6):
            _reject(
                "rate_limit",
                429,
                "too many calls from this address, try again in a minute",
                math.ceil(60 - (now - hits[0])),
            )
    ist = datetime.now(IST)
    if _daily["day"] != ist.date():
        _daily.update(day=ist.date(), n=0)
    if _daily["n"] >= _int_env("DEMO_CALLS_PER_DAY", 100):
        midnight = (ist + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        _reject(
            "daily_cap",
            429,
            "the demo has reached today's call limit, try again tomorrow",
            math.ceil((midnight - ist).total_seconds()),
        )

    suffix = secrets.token_hex(6)
    room = f"call-{suffix}"
    jwt = (
        api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
        .with_identity(f"caller-{suffix}")
        .with_name(name)
        .with_attributes({"phone": req.phone})
        .with_grants(api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True))
        .with_ttl(timedelta(minutes=15))
        .to_jwt()
    )
    if ip:
        hits.append(now)
    _daily["n"] += 1
    _issued.add(1)
    telemetry.call_id.set(room)
    telemetry.log(log, logging.INFO, "token issued", customer_id=customer_id, room=room)
    return {"url": LIVEKIT_PUBLIC_URL, "token": jwt, "room": room}


@app.get("/healthz")
def healthz():
    return {"ok": True}


# Last, as in the core bank: request duration metrics and spans for the call page's API
FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz")
