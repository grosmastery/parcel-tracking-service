import json
from datetime import timedelta

import httpx
import respx
from sqlalchemy import select

from app.models import EmailMessage, Shipment, StatusEvent, WebhookDelivery
from app.services.app_settings import set_notify_statuses
from app.services.polling import poll_carrier_once
from app.services.shipments import utcnow
from app.statuses import ShipmentStatus
from tests.conftest import NP_URL, UP_URL
from tests.factories import make_shipment, np_response, np_row, up_row


async def reload(session, shipment_id):
    return await session.get(Shipment, shipment_id, populate_existing=True)


async def test_full_lifecycle_records_history_emails_and_webhooks(session, sessionmaker, clients, settings):
    shipment = await make_shipment(session)
    client = clients["nova_poshta"]
    steps = [("1", None), ("5", None), ("7", {"ActualDeliveryDate": "2026-12-01 10:00:00"}), ("9", None)]
    now = utcnow()

    with respx.mock:
        route = respx.post(NP_URL)
        for code, extra in steps:
            route.mock(return_value=np_response(np_row(shipment.tracking_number, code, f"code {code}", **(extra or {}))))
            await poll_carrier_once(sessionmaker, client, settings, now)
            now += timedelta(hours=2)
        calls_before = route.call_count
        await poll_carrier_once(sessionmaker, client, settings, now + timedelta(days=1))

    shipment = await reload(session, shipment.id)
    events = (await session.scalars(select(StatusEvent).order_by(StatusEvent.id))).all()
    emails = (await session.scalars(select(EmailMessage).order_by(EmailMessage.id))).all()
    webhooks = (await session.scalars(select(WebhookDelivery).order_by(WebhookDelivery.seq))).all()

    assert shipment.status == ShipmentStatus.RECEIVED
    assert shipment.tracking_active is False
    assert shipment.next_poll_at is None
    assert shipment.received_at is not None
    assert route.call_count == calls_before
    assert [event.status for event in events] == ["created", "in_transit", "at_office", "received"]
    assert [email.kind for email in emails] == ["status:in_transit", "status:at_office"]
    assert "arrived" in emails[1].subject
    assert [hook.payload["shipment"]["status"] for hook in webhooks] == ["in_transit", "at_office", "received"]
    assert webhooks[0].payload["previous_status"] == "created"


async def test_polling_uses_batches_of_one_hundred(session, sessionmaker, clients, settings):
    for index in range(150):
        await make_shipment(session, ttn=f"2045{index:010d}", order=f"A-{index}")

    batch_sizes = []

    def respond(request):
        documents = json.loads(request.content)["methodProperties"]["Documents"]
        batch_sizes.append(len(documents))
        return np_response(*(np_row(doc["DocumentNumber"], "5") for doc in documents))

    with respx.mock:
        respx.post(NP_URL).mock(side_effect=respond)
        changed = await poll_carrier_once(sessionmaker, clients["nova_poshta"], settings, utcnow())

    assert batch_sizes == [100, 50]
    assert changed == 150


async def test_not_due_shipments_are_not_polled(session, sessionmaker, clients, settings):
    shipment = await make_shipment(session)
    with respx.mock:
        route = respx.post(NP_URL).mock(return_value=np_response(np_row(shipment.tracking_number, "5")))
        await poll_carrier_once(sessionmaker, clients["nova_poshta"], settings, utcnow())
        await poll_carrier_once(sessionmaker, clients["nova_poshta"], settings, utcnow() + timedelta(minutes=5))
        await poll_carrier_once(sessionmaker, clients["nova_poshta"], settings, utcnow() + timedelta(minutes=31))

    assert route.call_count == 2


async def test_carrier_failure_backs_off_without_status_change(session, sessionmaker, clients, settings):
    shipment = await make_shipment(session)
    now = utcnow()
    with respx.mock:
        respx.post(NP_URL).mock(return_value=httpx.Response(500))
        await poll_carrier_once(sessionmaker, clients["nova_poshta"], settings, now)

    shipment = await reload(session, shipment.id)
    assert shipment.status == ShipmentStatus.CREATED
    assert "failed" in shipment.last_poll_error
    assert shipment.next_poll_at >= now + timedelta(minutes=settings.poll_error_backoff_minutes - 1)


async def test_ukrposhta_polling_and_return(session, sessionmaker, clients, settings):
    shipment = await make_shipment(session, carrier="ukrposhta", ttn="0500100000001")
    with respx.mock:
        respx.post(UP_URL).mock(
            return_value=httpx.Response(200, json=[up_row("0500100000001", "10600", "Повернення", reason="Відмова")])
        )
        await poll_carrier_once(sessionmaker, clients["ukrposhta"], settings, utcnow())

    shipment = await reload(session, shipment.id)
    assert shipment.status == ShipmentStatus.RETURNED
    assert shipment.returned_at is not None
    assert shipment.tracking_active is False


async def test_email_statuses_are_configurable(session, sessionmaker, clients, settings):
    await set_notify_statuses(session, [ShipmentStatus.AT_OFFICE])
    shipment = await make_shipment(session)
    with respx.mock:
        respx.post(NP_URL).mock(return_value=np_response(np_row(shipment.tracking_number, "5")))
        await poll_carrier_once(sessionmaker, clients["nova_poshta"], settings, utcnow())

    assert (await session.scalars(select(EmailMessage))).all() == []


async def test_no_email_without_customer_email(session, sessionmaker, clients, settings):
    shipment = await make_shipment(session, email=None)
    with respx.mock:
        respx.post(NP_URL).mock(return_value=np_response(np_row(shipment.tracking_number, "7")))
        await poll_carrier_once(sessionmaker, clients["nova_poshta"], settings, utcnow())

    assert (await session.scalars(select(EmailMessage))).all() == []
    assert len((await session.scalars(select(WebhookDelivery))).all()) == 1
