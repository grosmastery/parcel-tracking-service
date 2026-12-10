import math
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import Shipment
from app.services.notifications import enqueue_reminder_email, enqueue_webhook
from app.services.tracking import RETURN_RISK_EVENT
from app.statuses import ShipmentStatus


async def process_pickup_reminders(session: AsyncSession, settings: Settings, now: datetime) -> dict[str, int]:
    reminder_threshold = now - timedelta(days=settings.reminder_after_days)
    risk_threshold = now - timedelta(days=settings.return_risk_after_days)

    reminders = 0
    reminder_candidates = await session.scalars(
        select(Shipment)
        .where(
            Shipment.status == ShipmentStatus.AT_OFFICE.value,
            Shipment.at_office_since <= reminder_threshold,
            Shipment.reminder_sent_at.is_(None),
        )
        .with_for_update(skip_locked=True)
    )
    for shipment in reminder_candidates.all():
        days = max(1, math.floor((now - shipment.at_office_since).total_seconds() / 86400))
        enqueue_reminder_email(session, shipment, days)
        shipment.reminder_sent_at = now
        reminders += 1

    flagged = 0
    risk_candidates = await session.scalars(
        select(Shipment)
        .where(
            Shipment.status == ShipmentStatus.AT_OFFICE.value,
            Shipment.at_office_since <= risk_threshold,
            Shipment.return_risk.is_(False),
        )
        .with_for_update(skip_locked=True)
    )
    for shipment in risk_candidates.all():
        shipment.return_risk = True
        shipment.return_risk_since = now
        enqueue_webhook(session, shipment, RETURN_RISK_EVENT, now)
        flagged += 1

    await session.commit()
    return {"reminders": reminders, "flagged": flagged}
