import httpx

from app.carriers.base import CarrierClient
from app.carriers.novaposhta import NovaPoshtaClient
from app.carriers.ukrposhta import UkrposhtaClient
from app.config import Settings
from app.statuses import Carrier


def build_carrier_clients(settings: Settings, http: httpx.AsyncClient) -> dict[Carrier, CarrierClient]:
    return {
        Carrier.NOVA_POSHTA: NovaPoshtaClient(
            http=http,
            api_url=settings.novaposhta_api_url,
            api_key=settings.novaposhta_api_key,
            batch_size=settings.novaposhta_batch_size,
            min_request_interval_seconds=settings.novaposhta_min_request_interval_seconds,
        ),
        Carrier.UKRPOSHTA: UkrposhtaClient(
            http=http,
            api_url=settings.ukrposhta_api_url,
            api_token=settings.ukrposhta_api_token,
            batch_size=settings.ukrposhta_batch_size,
            min_request_interval_seconds=settings.ukrposhta_min_request_interval_seconds,
        ),
    }
