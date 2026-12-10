import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta
from email.message import EmailMessage as MimeMessage

import aiosmtplib
import httpx
from sqlalchemy import and_, exists, select
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import EmailMessage, WebhookDelivery

logger = logging.getLogger(__name__)

PENDING = "pending"
DELIVERED = "delivered"
SENT = "sent"
FAILED = "failed"


def backoff_seconds(attempts: int, max_seconds: int, base: int = 5) -> int:
    return min(max_seconds, base * 2 ** max(0, attempts - 1))


def sign_payload(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def dispatch_webhooks(
    session: AsyncSession, http: httpx.AsyncClient, settings: Settings, now: datetime, limit: int = 50
) -> dict[str, int]:
    stats = {"delivered": 0, "retried": 0, "failed": 0}
    if not settings.webhook_url:
        return stats
    earlier = aliased(WebhookDelivery)
    blocked = exists().where(
        and_(
            earlier.shipment_id == WebhookDelivery.shipment_id,
            earlier.status == PENDING,
            earlier.seq < WebhookDelivery.seq,
        )
    )
    deliveries = (
        await session.scalars(
            select(WebhookDelivery)
            .where(WebhookDelivery.status == PENDING, WebhookDelivery.next_attempt_at <= now, ~blocked)
            .order_by(WebhookDelivery.seq)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for delivery in deliveries:
        body = json.dumps(
            {"event_id": str(delivery.id), **delivery.payload}, ensure_ascii=False, separators=(",", ":")
        ).encode()
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Id": str(delivery.id),
            "X-Webhook-Event": delivery.event_type,
            "X-Webhook-Attempt": str(delivery.attempts + 1),
        }
        if settings.webhook_secret:
            headers["X-Webhook-Signature"] = "sha256=" + sign_payload(settings.webhook_secret, body)
        delivery.attempts += 1
        connection_failed = False
        try:
            response = await http.post(
                settings.webhook_url, content=body, headers=headers, timeout=settings.webhook_timeout_seconds
            )
            delivery.last_response_code = response.status_code
            if 200 <= response.status_code < 300:
                delivery.status = DELIVERED
                delivery.delivered_at = now
                delivery.last_error = None
                stats["delivered"] += 1
                continue
            delivery.last_error = f"HTTP {response.status_code}: {response.text[:500]}"
        except httpx.HTTPError as exc:
            delivery.last_error = f"{type(exc).__name__}: {exc}"[:1000]
            connection_failed = True
        if now - delivery.created_at > timedelta(hours=settings.webhook_retry_window_hours):
            delivery.status = FAILED
            stats["failed"] += 1
        else:
            delivery.next_attempt_at = now + timedelta(
                seconds=backoff_seconds(delivery.attempts, settings.webhook_max_backoff_seconds)
            )
            stats["retried"] += 1
        if connection_failed:
            break
    await session.commit()
    return stats


def build_mime(settings: Settings, message: EmailMessage) -> MimeMessage:
    mime = MimeMessage()
    mime["From"] = settings.email_from
    mime["To"] = message.recipient
    mime["Subject"] = message.subject
    mime.set_content(message.body)
    return mime


async def send_pending_emails(session: AsyncSession, settings: Settings, now: datetime, limit: int = 20) -> int:
    messages = (
        await session.scalars(
            select(EmailMessage)
            .where(EmailMessage.status == PENDING, EmailMessage.next_attempt_at <= now)
            .order_by(EmailMessage.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).all()
    sent = 0
    for message in messages:
        message.attempts += 1
        try:
            await aiosmtplib.send(
                build_mime(settings, message),
                hostname=settings.smtp_host,
                port=settings.smtp_port,
                username=settings.smtp_username or None,
                password=settings.smtp_password or None,
                use_tls=settings.smtp_use_tls,
                start_tls=settings.smtp_start_tls,
                timeout=20,
            )
        except (aiosmtplib.SMTPException, OSError) as exc:
            message.last_error = f"{type(exc).__name__}: {exc}"[:1000]
            if message.attempts >= settings.email_max_attempts:
                message.status = FAILED
            else:
                message.next_attempt_at = now + timedelta(seconds=backoff_seconds(message.attempts, 1800, base=30))
            continue
        message.status = SENT
        message.sent_at = now
        message.last_error = None
        sent += 1
    await session.commit()
    return sent
