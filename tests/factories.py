import httpx

from app.schemas import ShipmentCreate
from app.services.shipments import register_shipment


def np_row(number: str, code: str, text: str = "status", **extra) -> dict:
    return {"Number": number, "StatusCode": code, "Status": text, **extra}


def np_response(*rows: dict) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "data": list(rows), "errors": [], "warnings": []})


def up_row(barcode: str, event: str, name: str = "event", date: str = "2026-12-01T10:00:00", reason=None) -> dict:
    return {"barcode": barcode, "event": event, "eventName": name, "eventReason": reason, "date": date}


async def make_shipment(session, carrier="nova_poshta", ttn="20450000000001", order="A-1", email="client@example.com", phone="0671234567"):
    shipment, _ = await register_shipment(
        session,
        ShipmentCreate(
            carrier=carrier,
            tracking_number=ttn,
            order_number=order,
            customer_phone=phone,
            customer_email=email,
        ),
    )
    return shipment
