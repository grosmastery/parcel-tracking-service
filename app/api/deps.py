import secrets

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from app.carriers.base import CarrierClient
from app.config import Settings, get_settings
from app.statuses import Carrier

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_api_key(
    api_key: str | None = Security(api_key_header),
    settings: Settings = Depends(get_settings),
) -> str:
    if api_key and any(secrets.compare_digest(api_key, valid) for valid in settings.api_keys):
        return api_key
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API key")


def get_carrier_clients(request: Request) -> dict[Carrier, CarrierClient]:
    return request.app.state.carrier_clients
