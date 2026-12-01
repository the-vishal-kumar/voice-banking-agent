"""Web service: serves the call page and mints short-lived LiveKit tokens for the demo callers."""

import logging
import os
import secrets
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from livekit import api
from pydantic import BaseModel

from voice_banking_agent import telemetry
from voice_banking_agent.seed.generate import DEMO_CALLERS

telemetry.setup("web")
log = logging.getLogger("web")
app = FastAPI(title="Gyaan Bank call page")

INDEX = Path(__file__).with_name("index.html")
PHONE_TO_NAME = {phone: name for name, phone, *_ in DEMO_CALLERS}


class TokenRequest(BaseModel):
    phone: str


@app.get("/")
def index():
    return FileResponse(INDEX, media_type="text/html")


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
        api.AccessToken(os.environ.get("LIVEKIT_API_KEY", "devkey"), os.environ.get("LIVEKIT_API_SECRET", "secret"))
        .with_identity(f"caller-{suffix}")
        .with_name(name)
        .with_attributes({"phone": req.phone})
        .with_grants(api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True))
        .with_ttl(timedelta(minutes=15))
        .to_jwt()
    )
    telemetry.call_id.set(room)
    telemetry.log(log, logging.INFO, "token issued", caller=name, phone=req.phone)
    return {"url": os.environ.get("LIVEKIT_PUBLIC_URL", "ws://localhost:7880"), "token": jwt, "room": room}


@app.get("/healthz")
def healthz():
    return {"ok": True}
