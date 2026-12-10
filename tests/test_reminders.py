from datetime import timedelta

from sqlalchemy import select

from app.models import EmailMessage, Shipment, WebhookDelivery
from app.services.reminders import process_pickup_reminders
from app.services.shipments import utcnow
from tests.factories import make_shipment


async def put_at_office(session, shipment_id, days):
    shipment = await session.get(Shipment, shipment_id)
    shipment.status = "at_office"
    shipment.at_office_since = utcnow() - timedelta(days=days)
    await session.commit()


async def test_reminder_after_three_days_only_once(session, settings):
    fresh = await make_shipment(session, ttn="20450000000001")
    waiting = await make_shipment(session, ttn="20450000000002", order="A-2")
    await put_at_office(session, fresh.id, 1)
    await put_at_office(session, waiting.id, 3.2)

    first = await process_pickup_reminders(session, settings, utcnow())
    second = await process_pickup_reminders(session, settings, utcnow())

    emails = (await session.scalars(select(EmailMessage))).all()
    assert first == {"reminders": 1, "flagged": 0}
    assert second == {"reminders": 0, "flagged": 0}
    assert len(emails) == 1
    assert emails[0].kind == "reminder:pickup"
    assert "A-2" in emails[0].subject
    assert "3 days" in emails[0].body


async def test_return_risk_after_five_days(api, session, settings):
    shipment = await make_shipment(session)
    await put_at_office(session, shipment.id, 5.5)

    result = await process_pickup_reminders(session, settings, utcnow())
    at_risk = (await api.get("/api/v1/shipments/at-risk")).json()
    webhooks = (await session.scalars(select(WebhookDelivery))).all()

    assert result == {"reminders": 1, "flagged": 1}
    assert [item["id"] for item in at_risk] == [shipment.id]
    assert at_risk[0]["return_risk"] is True
    assert at_risk[0]["days_at_office"] >= 5.5
    assert [hook.event_type for hook in webhooks] == ["shipment.return_risk"]
