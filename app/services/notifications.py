from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EmailMessage, Shipment, WebhookDelivery
from app.statuses import STATUS_LABELS, Carrier, ShipmentStatus

CARRIER_LABELS = {
    Carrier.NOVA_POSHTA: "Nova Poshta",
    Carrier.UKRPOSHTA: "Ukrposhta",
}

STATUS_EMAIL_TEMPLATES: dict[ShipmentStatus, tuple[str, str]] = {
    ShipmentStatus.CREATED: (
        "Order {order}: shipment created",
        "Your order {order} has been packed. Tracking number: {ttn} ({carrier}).",
    ),
    ShipmentStatus.IN_TRANSIT: (
        "Order {order} has been shipped",
        "Good news! Your order {order} is on its way.\nTracking number: {ttn} ({carrier}).",
    ),
    ShipmentStatus.AT_OFFICE: (
        "Order {order} has arrived at the pickup point",
        "Your order {order} has arrived and is waiting for you at the {carrier} pickup point.\n"
        "Tracking number: {ttn}.\nPlease pick it up within 5 days, otherwise it will be returned.",
    ),
    ShipmentStatus.RECEIVED: (
        "Order {order} has been received",
        "Your order {order} has been received. Thank you for shopping with us!",
    ),
    ShipmentStatus.RETURNED: (
        "Order {order} is being returned",
        "Your order {order} (tracking number {ttn}) is being returned to the sender. "
        "Contact our support if this is a mistake.",
    ),
}

REMINDER_TEMPLATE = (
    "Reminder: order {order} is waiting for you",
    "Your order {order} has been waiting at the {carrier} pickup point for {days} days.\n"
    "Tracking number: {ttn}.\nPlease pick it up soon, otherwise it will be returned to the sender.",
)


def _context(shipment: Shipment) -> dict[str, str]:
    return {
        "order": shipment.order_number,
        "ttn": shipment.tracking_number,
        "carrier": CARRIER_LABELS.get(Carrier(shipment.carrier), shipment.carrier),
    }


def enqueue_status_email(session: AsyncSession, shipment: Shipment, status: ShipmentStatus) -> EmailMessage | None:
    if not shipment.customer_email or status not in STATUS_EMAIL_TEMPLATES:
        return None
    subject, body = STATUS_EMAIL_TEMPLATES[status]
    context = _context(shipment)
    message = EmailMessage(
        shipment_id=shipment.id,
        kind=f"status:{status}",
        recipient=shipment.customer_email,
        subject=subject.format(**context),
        body=body.format(**context),
    )
    session.add(message)
    return message


def enqueue_reminder_email(session: AsyncSession, shipment: Shipment, days: int) -> EmailMessage | None:
    if not shipment.customer_email:
        return None
    subject, body = REMINDER_TEMPLATE
    context = _context(shipment) | {"days": str(days)}
    message = EmailMessage(
        shipment_id=shipment.id,
        kind="reminder:pickup",
        recipient=shipment.customer_email,
        subject=subject.format(**context),
        body=body.format(**context),
    )
    session.add(message)
    return message


def shipment_payload(shipment: Shipment) -> dict:
    return {
        "id": shipment.id,
        "carrier": shipment.carrier,
        "tracking_number": shipment.tracking_number,
        "order_number": shipment.order_number,
        "status": shipment.status,
        "status_label": STATUS_LABELS[ShipmentStatus(shipment.status)],
        "carrier_status_code": shipment.carrier_status_code,
        "carrier_status_text": shipment.carrier_status_text,
        "return_risk": shipment.return_risk,
    }


def enqueue_webhook(
    session: AsyncSession,
    shipment: Shipment,
    event_type: str,
    occurred_at: datetime,
    extra: dict | None = None,
) -> WebhookDelivery:
    delivery = WebhookDelivery(shipment_id=shipment.id, event_type=event_type, payload={})
    session.add(delivery)
    payload = {
        "event_type": event_type,
        "occurred_at": occurred_at.isoformat(),
        "shipment": shipment_payload(shipment),
    }
    if extra:
        payload.update(extra)
    delivery.payload = payload
    return delivery
