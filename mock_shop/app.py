import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request

SECRET = os.getenv("WEBHOOK_SECRET", "")
EVENTS_FILE = Path(os.getenv("EVENTS_FILE", "/data/events.jsonl"))

app = FastAPI(title="Shop webhook receiver mock")


def read_events() -> list[dict]:
    if not EVENTS_FILE.exists():
        return []
    return [json.loads(line) for line in EVENTS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]


@app.post("/webhooks/parcels")
async def receive(request: Request) -> dict:
    body = await request.body()
    if SECRET:
        expected = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, request.headers.get("x-webhook-signature", "")):
            raise HTTPException(status_code=401, detail="Bad signature")
    event = json.loads(body)
    known = {item["event"].get("event_id") for item in read_events()}
    duplicate = event.get("event_id") in known
    if not duplicate:
        EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "received_at": datetime.now(timezone.utc).isoformat(),
            "attempt": request.headers.get("x-webhook-attempt"),
            "event": event,
        }
        with EVENTS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"ok": True, "duplicate": duplicate}


@app.get("/events")
async def events() -> list[dict]:
    return read_events()


@app.delete("/events")
async def clear_events() -> dict:
    EVENTS_FILE.unlink(missing_ok=True)
    return {"ok": True}


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}
