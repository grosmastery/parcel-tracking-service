import asyncio
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from app.statuses import Carrier, ShipmentStatus

KYIV_TZ = ZoneInfo("Europe/Kyiv")


class CarrierError(Exception):
    pass


@dataclass(frozen=True)
class TrackingRequest:
    tracking_number: str
    phone: str | None = None


@dataclass(frozen=True)
class TrackingResult:
    tracking_number: str
    found: bool
    status: ShipmentStatus | None = None
    carrier_status_code: str | None = None
    carrier_status_text: str | None = None
    occurred_at: datetime | None = None


class CarrierClient(Protocol):
    carrier: Carrier
    batch_size: int

    async def track(self, requests: list[TrackingRequest]) -> dict[str, TrackingResult]: ...


class RateLimiter:
    def __init__(self, min_interval_seconds: float) -> None:
        self._min_interval = min_interval_seconds
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last_call + self._min_interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last_call = time.monotonic()


def parse_local_datetime(value: str | None, formats: tuple[str, ...]) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    for fmt in formats:
        try:
            parsed = datetime.strptime(value, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=KYIV_TZ)
        return parsed
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KYIV_TZ)
    return parsed
