import httpx

from app.carriers.base import (
    CarrierError,
    RateLimiter,
    TrackingRequest,
    TrackingResult,
    parse_local_datetime,
)
from app.statuses import Carrier, ShipmentStatus

NP_STATUS_MAP: dict[str, ShipmentStatus] = {
    "1": ShipmentStatus.CREATED,
    "4": ShipmentStatus.IN_TRANSIT,
    "41": ShipmentStatus.IN_TRANSIT,
    "5": ShipmentStatus.IN_TRANSIT,
    "6": ShipmentStatus.IN_TRANSIT,
    "12": ShipmentStatus.IN_TRANSIT,
    "101": ShipmentStatus.IN_TRANSIT,
    "104": ShipmentStatus.IN_TRANSIT,
    "111": ShipmentStatus.IN_TRANSIT,
    "112": ShipmentStatus.IN_TRANSIT,
    "7": ShipmentStatus.AT_OFFICE,
    "8": ShipmentStatus.AT_OFFICE,
    "14": ShipmentStatus.AT_OFFICE,
    "9": ShipmentStatus.RECEIVED,
    "10": ShipmentStatus.RECEIVED,
    "11": ShipmentStatus.RECEIVED,
    "106": ShipmentStatus.RECEIVED,
    "102": ShipmentStatus.RETURNED,
    "103": ShipmentStatus.RETURNED,
    "105": ShipmentStatus.RETURNED,
    "108": ShipmentStatus.RETURNED,
}

NP_NOT_FOUND_CODES = frozenset({"2", "3"})

NP_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d")


def map_np_status(code: str) -> ShipmentStatus | None:
    return NP_STATUS_MAP.get(code)


class NovaPoshtaClient:
    carrier = Carrier.NOVA_POSHTA

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_url: str,
        api_key: str,
        batch_size: int = 100,
        min_request_interval_seconds: float = 2.0,
    ) -> None:
        self._http = http
        self._api_url = api_url
        self._api_key = api_key
        self.batch_size = min(batch_size, 100)
        self._limiter = RateLimiter(min_request_interval_seconds)

    async def track(self, requests: list[TrackingRequest]) -> dict[str, TrackingResult]:
        if not requests:
            return {}
        if len(requests) > self.batch_size:
            raise ValueError("Batch is larger than the allowed batch size")
        documents = []
        for item in requests:
            document = {"DocumentNumber": item.tracking_number}
            if item.phone:
                document["Phone"] = item.phone
            documents.append(document)
        body = {
            "apiKey": self._api_key,
            "modelName": "TrackingDocument",
            "calledMethod": "getStatusDocuments",
            "methodProperties": {"Documents": documents},
        }
        await self._limiter.wait()
        try:
            response = await self._http.post(self._api_url, json=body)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise CarrierError(f"Nova Poshta request failed: {exc}") from exc
        if not data.get("success"):
            raise CarrierError(f"Nova Poshta error: {data.get('errors') or data.get('errorCodes')}")
        results: dict[str, TrackingResult] = {}
        for row in data.get("data") or []:
            result = self._parse_row(row)
            if result is not None:
                results[result.tracking_number] = result
        for item in requests:
            results.setdefault(item.tracking_number, TrackingResult(item.tracking_number, found=False))
        return results

    def _parse_row(self, row: dict) -> TrackingResult | None:
        number = str(row.get("Number") or "").strip()
        if not number:
            return None
        code = str(row.get("StatusCode") or "").strip()
        text = row.get("Status")
        if code in NP_NOT_FOUND_CODES or not code:
            return TrackingResult(number, found=False, carrier_status_code=code or None, carrier_status_text=text)
        status = map_np_status(code)
        occurred_at = None
        if status == ShipmentStatus.AT_OFFICE:
            occurred_at = parse_local_datetime(row.get("ActualDeliveryDate"), NP_DATE_FORMATS)
        elif status == ShipmentStatus.RECEIVED:
            occurred_at = parse_local_datetime(row.get("RecipientDateTime"), NP_DATE_FORMATS)
        return TrackingResult(
            tracking_number=number,
            found=True,
            status=status,
            carrier_status_code=code,
            carrier_status_text=text,
            occurred_at=occurred_at,
        )
