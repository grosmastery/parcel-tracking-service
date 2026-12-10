import httpx

from app.carriers.base import (
    CarrierError,
    RateLimiter,
    TrackingRequest,
    TrackingResult,
    parse_local_datetime,
)
from app.statuses import Carrier, ShipmentStatus

UP_EVENT_MAP: dict[str, ShipmentStatus] = {
    "10100": ShipmentStatus.CREATED,
    "20700": ShipmentStatus.IN_TRANSIT,
    "20800": ShipmentStatus.IN_TRANSIT,
    "20900": ShipmentStatus.IN_TRANSIT,
    "21500": ShipmentStatus.IN_TRANSIT,
    "31100": ShipmentStatus.IN_TRANSIT,
    "31200": ShipmentStatus.IN_TRANSIT,
    "31300": ShipmentStatus.IN_TRANSIT,
    "21700": ShipmentStatus.AT_OFFICE,
    "48000": ShipmentStatus.AT_OFFICE,
    "41000": ShipmentStatus.RECEIVED,
    "41010": ShipmentStatus.RECEIVED,
    "41020": ShipmentStatus.RECEIVED,
    "10600": ShipmentStatus.RETURNED,
    "10700": ShipmentStatus.RETURNED,
}

UP_RETURN_KEYWORDS = ("return", "поверн", "поверт", "відмов")

UP_DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S")


def map_up_event(event: str, name: str | None, reason: str | None) -> ShipmentStatus | None:
    text = " ".join(filter(None, [name, reason])).lower()
    if any(keyword in text for keyword in UP_RETURN_KEYWORDS):
        return ShipmentStatus.RETURNED
    if event in UP_EVENT_MAP:
        return UP_EVENT_MAP[event]
    if event.startswith("1"):
        return ShipmentStatus.CREATED
    if event.startswith(("2", "3")):
        return ShipmentStatus.IN_TRANSIT
    return None


class UkrposhtaClient:
    carrier = Carrier.UKRPOSHTA

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_url: str,
        api_token: str,
        batch_size: int = 50,
        min_request_interval_seconds: float = 2.0,
    ) -> None:
        self._http = http
        self._api_url = api_url.rstrip("/")
        self._api_token = api_token
        self.batch_size = batch_size
        self._limiter = RateLimiter(min_request_interval_seconds)

    async def track(self, requests: list[TrackingRequest]) -> dict[str, TrackingResult]:
        if not requests:
            return {}
        if len(requests) > self.batch_size:
            raise ValueError("Batch is larger than the allowed batch size")
        barcodes = [item.tracking_number for item in requests]
        await self._limiter.wait()
        try:
            response = await self._http.post(
                f"{self._api_url}/statuses/last",
                params={"lang": "uk"},
                json=barcodes,
                headers={"Authorization": f"Bearer {self._api_token}"},
            )
            if response.status_code >= 500 or response.status_code in (401, 403, 429):
                response.raise_for_status()
            data = response.json() if response.status_code < 400 else []
        except (httpx.HTTPError, ValueError) as exc:
            raise CarrierError(f"Ukrposhta request failed: {exc}") from exc
        if isinstance(data, dict):
            data = [data]
        results: dict[str, TrackingResult] = {}
        for row in data:
            result = self._parse_row(row)
            if result is not None:
                results[result.tracking_number] = result
        for barcode in barcodes:
            results.setdefault(barcode, TrackingResult(barcode, found=False))
        return results

    def _parse_row(self, row: dict) -> TrackingResult | None:
        barcode = str(row.get("barcode") or "").strip()
        if not barcode:
            return None
        event = str(row.get("event") or "").strip()
        if not event:
            return TrackingResult(barcode, found=False)
        name = row.get("eventName")
        reason = row.get("eventReason")
        status = map_up_event(event, name, reason)
        text = name if not reason else f"{name} ({reason})"
        return TrackingResult(
            tracking_number=barcode,
            found=True,
            status=status,
            carrier_status_code=event,
            carrier_status_text=text,
            occurred_at=parse_local_datetime(row.get("date"), UP_DATE_FORMATS),
        )
