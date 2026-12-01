"""Web service: serves the call page and mints short-lived LiveKit tokens for the demo callers."""

import logging
import os
import secrets
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from livekit import api
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel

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
PHONE_TO_NAME = {phone: name for name, phone, *_ in DEMO_CALLERS}


class TokenRequest(BaseModel):
    phone: str


@app.get("/")
def index():
    return FileResponse(INDEX, media_type="text/html", headers={"Content-Security-Policy": CSP})


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)  # no icon: answer quietly instead of logging a 404 per page load


@app.get("/callers")
def callers():
    return [{"name": name, "phone": phone} for name, phone, *_ in DEMO_CALLERS]


@app.post("/token")
def token(req: TokenRequest):
    name = PHONE_TO_NAME.get(req.phone)
    if name is None:
        raise HTTPException(400, "unknown demo caller")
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
    telemetry.call_id.set(room)
    telemetry.log(log, logging.INFO, "token issued", caller=name, phone=req.phone)
    return {"url": LIVEKIT_PUBLIC_URL, "token": jwt, "room": room}


@app.get("/healthz")
def healthz():
    return {"ok": True}


# Last, as in the core bank: request duration metrics and spans for the call page's API
FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz")
