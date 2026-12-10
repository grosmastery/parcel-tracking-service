from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.carriers.base import TrackingResult
from app.config import Settings
from app.models import Shipment, StatusEvent
from app.services.notifications import enqueue_status_email, enqueue_webhook
from app.statuses import TERMINAL_STATUSES, ShipmentStatus

STATUS_CHANGED_EVENT = "shipment.status_changed"
RETURN_RISK_EVENT = "shipment.return_risk"


def poll_interval(settings: Settings, status: ShipmentStatus) -> timedelta:
    minutes = {
        ShipmentStatus.CREATED: settings.poll_interval_created_minutes,
        ShipmentStatus.IN_TRANSIT: settings.poll_interval_in_transit_minutes,
        ShipmentStatus.AT_OFFICE: settings.poll_interval_at_office_minutes,
    }.get(status, settings.poll_interval_in_transit_minutes)
    return timedelta(minutes=minutes)


def _schedule_next_poll(shipment: Shipment, settings: Settings, now: datetime) -> None:
    status = ShipmentStatus(shipment.status)
    expired = shipment.created_at is not None and now - shipment.created_at > timedelta(
        days=settings.poll_stop_after_days
    )
    if status in TERMINAL_STATUSES or expired:
        shipment.tracking_active = False
        shipment.next_poll_at = None
        return
    shipment.next_poll_at = now + poll_interval(settings, status)


def apply_tracking_result(
    session: AsyncSession,
    shipment: Shipment,
    result: TrackingResult,
    settings: Settings,
    notify_statuses: set[ShipmentStatus],
    now: datetime,
) -> bool:
    shipment.last_polled_at = now
    shipment.last_poll_error = None
    changed = False

    if result.found:
        new_status = result.status
        carrier_changed = (
            result.carrier_status_code != shipment.carrier_status_code
            or result.carrier_status_text != shipment.carrier_status_text
        )
        if new_status is not None and new_status != shipment.status:
            change_status(session, shipment, new_status, result, notify_statuses, now)
            changed = True
        elif carrier_changed:
            shipment.carrier_status_code = result.carrier_status_code
            shipment.carrier_status_text = result.carrier_status_text
            session.add(
                StatusEvent(
                    shipment_id=shipment.id,
                    status=shipment.status,
                    carrier_status_code=result.carrier_status_code,
                    carrier_status_text=result.carrier_status_text,
                    occurred_at=result.occurred_at or now,
                )
            )
    else:
        shipment.last_poll_error = "Not found at carrier yet"

    _schedule_next_poll(shipment, settings, now)
    return changed


def change_status(
    session: AsyncSession,
    shipment: Shipment,
    new_status: ShipmentStatus,
    result: TrackingResult,
    notify_statuses: set[ShipmentStatus],
    now: datetime,
) -> None:
    previous_status = shipment.status
    occurred_at = result.occurred_at or now
    if occurred_at > now:
        occurred_at = now

    shipment.status = new_status
    shipment.status_changed_at = occurred_at
    shipment.carrier_status_code = result.carrier_status_code
    shipment.carrier_status_text = result.carrier_status_text

    if new_status == ShipmentStatus.IN_TRANSIT and shipment.shipped_at is None:
        shipment.shipped_at = occurred_at
    if new_status == ShipmentStatus.AT_OFFICE:
        shipment.at_office_since = occurred_at
        shipment.reminder_sent_at = None
        shipment.return_risk = False
        shipment.return_risk_since = None
        if shipment.shipped_at is None:
            shipment.shipped_at = occurred_at
    else:
        shipment.return_risk = False
        shipment.return_risk_since = None
    if new_status == ShipmentStatus.RECEIVED:
        shipment.received_at = occurred_at
    if new_status == ShipmentStatus.RETURNED:
        shipment.returned_at = occurred_at

    session.add(
        StatusEvent(
            shipment_id=shipment.id,
            status=new_status,
            carrier_status_code=result.carrier_status_code,
            carrier_status_text=result.carrier_status_text,
            occurred_at=occurred_at,
        )
    )
    enqueue_webhook(
        session,
        shipment,
        STATUS_CHANGED_EVENT,
        occurred_at,
        extra={"previous_status": previous_status},
    )
    if new_status in notify_statuses:
        enqueue_status_email(session, shipment, new_status)
