import hashlib
import hmac
import json
from datetime import timedelta

import aiosmtplib
import httpx
import respx
from sqlalchemy import select

from app.models import EmailMessage, Shipment, WebhookDelivery
from app.services.delivery import backoff_seconds, dispatch_webhooks, send_pending_emails
from app.services.notifications import enqueue_status_email, enqueue_webhook
from app.services.shipments import utcnow
from app.statuses import ShipmentStatus
from tests.factories import make_shipment

SHOP_URL = "https://shop.test/webhooks/parcels"


async def add_webhooks(session, shipment_id, count):
    shipment = await session.get(Shipment, shipment_id)
    for index in range(count):
        enqueue_webhook(session, shipment, "shipment.status_changed", utcnow(), extra={"n": index})
    await session.commit()


async def deliveries(session):
    session.expire_all()
    return (await session.scalars(select(WebhookDelivery).order_by(WebhookDelivery.seq))).all()


def test_backoff_is_capped():
    assert [backoff_seconds(n, 60) for n in range(1, 7)] == [5, 10, 20, 40, 60, 60]


async def test_webhook_signed_delivery(session, http, settings):
    shipment = await make_shipment(session)
    await add_webhooks(session, shipment.id, 1)

    with respx.mock:
        route = respx.post(SHOP_URL).mock(return_value=httpx.Response(200))
        stats = await dispatch_webhooks(session, http, settings, utcnow())

    request = route.calls.last.request
    expected = hmac.new(b"test-secret", request.content, hashlib.sha256).hexdigest()
    body = json.loads(request.content)
    assert stats["delivered"] == 1
    assert request.headers["X-Webhook-Signature"] == f"sha256={expected}"
    assert body["event_id"] == request.headers["X-Webhook-Id"]
    assert body["shipment"]["tracking_number"] == shipment.tracking_number
    assert (await deliveries(session))[0].status == "delivered"


async def test_webhooks_survive_shop_outage_and_keep_order(session, http, settings):
    shipment = await make_shipment(session)
    other = await make_shipment(session, ttn="20450000000009", order="B-1")
    shipment_id = shipment.id
    await add_webhooks(session, shipment.id, 3)
    await add_webhooks(session, other.id, 1)
    now = utcnow()
    received = []

    with respx.mock:
        route = respx.post(SHOP_URL)
        route.mock(side_effect=httpx.ConnectError("shop is down"))
        for minute in range(10):
            await dispatch_webhooks(session, http, settings, now + timedelta(minutes=minute))
        assert all(item.status == "pending" for item in await deliveries(session))

        def accept(request):
            received.append(json.loads(request.content))
            return httpx.Response(200)

        route.mock(side_effect=accept)
        later = now + timedelta(minutes=10, seconds=settings.webhook_max_backoff_seconds)
        for step in range(5):
            await dispatch_webhooks(session, http, settings, later + timedelta(seconds=step))

    items = await deliveries(session)
    assert all(item.status == "delivered" for item in items)
    assert [event["n"] for event in received if event["shipment"]["id"] == shipment_id] == [0, 1, 2]
    assert len(received) == 4


async def test_webhook_server_error_is_retried(session, http, settings):
    shipment = await make_shipment(session)
    await add_webhooks(session, shipment.id, 1)
    now = utcnow()

    with respx.mock:
        respx.post(SHOP_URL).mock(return_value=httpx.Response(503, text="maintenance"))
        stats = await dispatch_webhooks(session, http, settings, now)

    item = (await deliveries(session))[0]
    assert stats["retried"] == 1
    assert item.status == "pending"
    assert item.attempts == 1
    assert item.last_response_code == 503
    assert item.next_attempt_at > now


async def test_webhook_marked_failed_after_retry_window(session, http, settings):
    shipment = await make_shipment(session)
    await add_webhooks(session, shipment.id, 1)

    with respx.mock:
        respx.post(SHOP_URL).mock(return_value=httpx.Response(500))
        await dispatch_webhooks(
            session, http, settings, utcnow() + timedelta(hours=settings.webhook_retry_window_hours + 1)
        )

    assert (await deliveries(session))[0].status == "failed"


async def test_emails_are_sent_and_retried(session, settings, monkeypatch):
    shipment = await make_shipment(session)
    enqueue_status_email(session, shipment, ShipmentStatus.AT_OFFICE)
    await session.commit()
    sent = []

    async def broken_send(message, **kwargs):
        raise aiosmtplib.SMTPConnectError("down")

    async def fake_send(message, **kwargs):
        sent.append(message)

    monkeypatch.setattr(aiosmtplib, "send", broken_send)
    assert await send_pending_emails(session, settings, utcnow()) == 0
    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    assert await send_pending_emails(session, settings, utcnow() + timedelta(hours=1)) == 1

    session.expire_all()
    message = (await session.scalars(select(EmailMessage))).one()
    assert message.status == "sent"
    assert message.attempts == 2
    assert sent[0]["To"] == "client@example.com"
    assert "pickup point" in sent[0]["Subject"]
