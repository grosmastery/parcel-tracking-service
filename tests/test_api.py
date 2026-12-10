from datetime import timedelta

import httpx
import respx

from app.models import Shipment
from app.services.shipments import utcnow
from tests.conftest import NP_URL
from tests.factories import make_shipment, np_response, np_row


async def test_requires_api_key(api):
    response = await api.get("/api/v1/shipments", params={"q": "1"}, headers={"X-API-Key": "wrong"})
    assert response.status_code == 401


async def test_register_shipment_is_idempotent(api):
    payload = {
        "carrier": "np",
        "tracking_number": "2045 0000 0000 01",
        "order_number": "A-1001",
        "customer_phone": "+38 (067) 123-45-67",
        "customer_email": "client@example.com",
    }
    first = await api.post("/api/v1/shipments", json=payload)
    second = await api.post("/api/v1/shipments", json=payload | {"order_number": "A-1001-B"})

    assert first.status_code == 200
    assert first.json()["created"] is True
    assert first.json()["shipment"]["tracking_number"] == "20450000000001"
    assert first.json()["shipment"]["customer_phone"] == "380671234567"
    assert first.json()["shipment"]["status"] == "created"
    assert second.json()["created"] is False
    assert second.json()["shipment"]["id"] == first.json()["shipment"]["id"]
    assert second.json()["shipment"]["order_number"] == "A-1001-B"


async def test_register_rejects_invalid_payload(api):
    response = await api.post(
        "/api/v1/shipments",
        json={"carrier": "dhl", "tracking_number": "123456", "order_number": "A", "customer_email": "bad"},
    )
    assert response.status_code == 422


async def test_search_by_phone_tracking_and_order(api, session):
    await make_shipment(session, ttn="20450000000001", order="A-1", phone="+380 67 123 45 67")
    await make_shipment(session, ttn="20450000000002", order="A-2", phone="0501112233")

    by_phone = await api.get("/api/v1/shipments", params={"phone": "067-123-45-67"})
    by_ttn = await api.get("/api/v1/shipments", params={"tracking_number": "20450000000002"})
    by_order = await api.get("/api/v1/shipments", params={"order_number": "A-1"})
    by_query = await api.get("/api/v1/shipments", params={"q": "380501112233"})
    empty = await api.get("/api/v1/shipments")

    assert [item["order_number"] for item in by_phone.json()] == ["A-1"]
    assert [item["order_number"] for item in by_ttn.json()] == ["A-2"]
    assert [item["tracking_number"] for item in by_order.json()] == ["20450000000001"]
    assert [item["order_number"] for item in by_query.json()] == ["A-2"]
    assert empty.status_code == 400


async def test_csv_import(api):
    content = (
        "carrier;ttn;order;phone;email\n"
        "np;20450000000001;A-1;0671234567;a@example.com\n"
        "ukrposhta;0500100000001;A-2;;\n"
        "unknown;123456;A-3;;\n"
        "np;20450000000001;A-1;0671234567;a@example.com\n"
    ).encode()
    response = await api.post(
        "/api/v1/shipments/import", files={"file": ("shipments.csv", content, "text/csv")}
    )

    body = response.json()
    assert response.status_code == 200
    assert body["created"] == 2
    assert body["updated"] == 1
    assert body["failed"] == 1
    assert body["errors"][0]["row"] == 4


async def test_shipment_detail_and_refresh(api, session):
    shipment = await make_shipment(session)
    with respx.mock:
        respx.post(NP_URL).mock(return_value=np_response(np_row(shipment.tracking_number, "5", "In transit")))
        response = await api.post(f"/api/v1/shipments/{shipment.id}/refresh")

    body = response.json()
    assert body["status"] == "in_transit"
    assert [event["status"] for event in body["events"]] == ["in_transit"]
    assert (await api.get("/api/v1/shipments/999999")).status_code == 404


async def test_notification_settings_roundtrip(api):
    initial = await api.get("/api/v1/settings/notifications")
    updated = await api.put("/api/v1/settings/notifications", json={"notify_statuses": ["at_office", "received"]})
    invalid = await api.put("/api/v1/settings/notifications", json={"notify_statuses": ["lost"]})

    assert initial.json() == {"notify_statuses": ["at_office", "in_transit"]}
    assert updated.json() == {"notify_statuses": ["at_office", "received"]}
    assert (await api.get("/api/v1/settings/notifications")).json() == updated.json()
    assert invalid.status_code == 422


async def test_stats(api, session):
    now = utcnow()
    delivered = await make_shipment(session, ttn="20450000000001")
    returned = await make_shipment(session, ttn="20450000000002")
    await make_shipment(session, ttn="20450000000003")
    delivered = await session.get(Shipment, delivered.id)
    returned = await session.get(Shipment, returned.id)
    delivered.status = "received"
    delivered.shipped_at = now - timedelta(hours=50)
    delivered.received_at = now - timedelta(hours=2)
    returned.status = "returned"
    returned.returned_at = now - timedelta(hours=1)
    await session.commit()

    response = await api.get(
        "/api/v1/stats",
        params={"date_from": (now - timedelta(days=1)).isoformat(), "date_to": (now + timedelta(hours=1)).isoformat()},
    )

    body = response.json()
    assert body["registered"] == 3
    assert body["delivered"] == 1
    assert body["returned"] == 1
    assert body["average_delivery_hours"] == 48.0
