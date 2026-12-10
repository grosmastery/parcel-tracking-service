import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

KYIV_TZ = ZoneInfo("Europe/Kyiv")
AUTO_ADVANCE_SECONDS = float(os.getenv("MOCK_AUTO_ADVANCE_SECONDS", "0"))
AUTO_STAGES = ["created", "in_transit", "at_office"]

NP_CODES = {
    "created": ("1", "Відправник самостійно створив цю накладну, але ще не надав до відправки"),
    "in_transit": ("5", "Відправлення прямує до міста одержувача"),
    "at_office": ("7", "Прибув на відділення"),
    "received": ("9", "Відправлення отримано"),
    "returned": ("102", "Відмова від отримання"),
}

UP_EVENTS = {
    "created": ("10100", "Відправлення прийняте", None),
    "in_transit": ("20700", "Відправлення прямує до відділення одержувача", None),
    "at_office": ("48000", "Надійшло у відділення зв'язку", None),
    "received": ("41000", "Відправлення вручене", None),
    "returned": ("10600", "Відправлення повертається відправнику", "Відмова адресата"),
}


@dataclass
class Parcel:
    carrier: str
    number: str
    created_at: datetime
    status: str = "created"
    changed_at: datetime | None = None
    manual: bool = False
    history: list[dict] = field(default_factory=list)

    def current(self, now: datetime) -> tuple[str, datetime]:
        if self.manual or AUTO_ADVANCE_SECONDS <= 0:
            return self.status, self.changed_at or self.created_at
        stage = min(len(AUTO_STAGES) - 1, int((now - self.created_at).total_seconds() // AUTO_ADVANCE_SECONDS))
        return AUTO_STAGES[stage], self.created_at + timedelta(seconds=stage * AUTO_ADVANCE_SECONDS)


PARCELS: dict[tuple[str, str], Parcel] = {}
REQUEST_LOG: list[dict] = []

app = FastAPI(title="Carrier API mock")


def now_local() -> datetime:
    return datetime.now(KYIV_TZ).replace(microsecond=0)


def get_parcel(carrier: str, number: str) -> Parcel:
    key = (carrier, number)
    if key not in PARCELS:
        PARCELS[key] = Parcel(carrier=carrier, number=number, created_at=now_local())
    return PARCELS[key]


def log_request(carrier: str, numbers: list[str]) -> None:
    REQUEST_LOG.append({"carrier": carrier, "numbers": numbers, "at": now_local().isoformat()})
    del REQUEST_LOG[:-200]


@app.post("/np/v2.0/json/")
async def nova_poshta(request: Request) -> dict:
    body = await request.json()
    if not body.get("apiKey"):
        return {"success": False, "data": [], "errors": ["API key is required"], "warnings": []}
    if body.get("modelName") != "TrackingDocument" or body.get("calledMethod") != "getStatusDocuments":
        return {"success": False, "data": [], "errors": ["Method is not supported by mock"], "warnings": []}
    documents = body.get("methodProperties", {}).get("Documents", [])
    if len(documents) > 100:
        return {"success": False, "data": [], "errors": ["Too many documents"], "warnings": []}
    log_request("nova_poshta", [doc.get("DocumentNumber") for doc in documents])
    now = now_local()
    data = []
    for document in documents:
        number = str(document.get("DocumentNumber", ""))
        if number.startswith("000"):
            data.append({"Number": number, "StatusCode": "3", "Status": "Номер не знайдено"})
            continue
        status, changed_at = get_parcel("nova_poshta", number).current(now)
        code, text = NP_CODES[status]
        row = {"Number": number, "StatusCode": code, "Status": text, "DateCreated": now.strftime("%d-%m-%Y %H:%M:%S")}
        if status == "at_office":
            row["ActualDeliveryDate"] = changed_at.strftime("%Y-%m-%d %H:%M:%S")
        if status == "received":
            row["RecipientDateTime"] = changed_at.strftime("%d.%m.%Y %H:%M:%S")
        data.append(row)
    return {"success": True, "data": data, "errors": [], "warnings": [], "info": [], "messageCodes": []}


@app.post("/up/status-tracking/0.0.1/statuses/last")
async def ukrposhta(request: Request) -> list[dict]:
    if not request.headers.get("authorization", "").removeprefix("Bearer ").strip():
        raise HTTPException(status_code=401, detail="Unauthorized")
    barcodes = await request.json()
    log_request("ukrposhta", barcodes)
    now = now_local()
    result = []
    for barcode in barcodes:
        if str(barcode).startswith("000"):
            continue
        status, changed_at = get_parcel("ukrposhta", str(barcode)).current(now)
        event, name, reason = UP_EVENTS[status]
        result.append(
            {
                "barcode": barcode,
                "step": 1,
                "date": changed_at.strftime("%Y-%m-%dT%H:%M:%S"),
                "index": "01001",
                "name": "Київ",
                "event": event,
                "eventName": name,
                "eventReason": reason,
                "country": "Україна",
                "mailType": 1,
            }
        )
    return result


class ParcelUpdate(BaseModel):
    status: str
    days_ago: float = 0


@app.put("/admin/parcels/{carrier}/{number}")
async def set_parcel_status(carrier: str, number: str, update: ParcelUpdate) -> dict:
    if carrier not in ("nova_poshta", "ukrposhta"):
        raise HTTPException(status_code=400, detail="carrier must be nova_poshta or ukrposhta")
    if update.status not in NP_CODES:
        raise HTTPException(status_code=400, detail=f"status must be one of {sorted(NP_CODES)}")
    parcel = get_parcel(carrier, number)
    parcel.status = update.status
    parcel.changed_at = now_local() - timedelta(days=update.days_ago)
    parcel.manual = True
    parcel.history.append({"status": update.status, "changed_at": parcel.changed_at.isoformat()})
    return describe(parcel)


@app.get("/admin/parcels")
async def list_parcels() -> list[dict]:
    return [describe(parcel) for parcel in PARCELS.values()]


@app.get("/admin/requests")
async def list_requests() -> list[dict]:
    return REQUEST_LOG


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def describe(parcel: Parcel) -> dict:
    status, changed_at = parcel.current(now_local())
    return {
        "carrier": parcel.carrier,
        "number": parcel.number,
        "status": status,
        "changed_at": changed_at.isoformat(),
        "manual": parcel.manual,
        "history": parcel.history,
    }
