import json

import httpx
import pytest
import respx

from app.carriers.base import CarrierError, TrackingRequest
from app.carriers.novaposhta import map_np_status
from app.carriers.ukrposhta import map_up_event
from app.statuses import ShipmentStatus
from tests.conftest import NP_URL, UP_URL
from tests.factories import np_response, np_row, up_row


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("1", ShipmentStatus.CREATED),
        ("5", ShipmentStatus.IN_TRANSIT),
        ("101", ShipmentStatus.IN_TRANSIT),
        ("7", ShipmentStatus.AT_OFFICE),
        ("8", ShipmentStatus.AT_OFFICE),
        ("9", ShipmentStatus.RECEIVED),
        ("11", ShipmentStatus.RECEIVED),
        ("102", ShipmentStatus.RETURNED),
        ("103", ShipmentStatus.RETURNED),
        ("999", None),
    ],
)
def test_nova_poshta_status_mapping(code, expected):
    assert map_np_status(code) == expected


@pytest.mark.parametrize(
    ("event", "name", "reason", "expected"),
    [
        ("10100", "Accepted", None, ShipmentStatus.CREATED),
        ("20700", "In transit", None, ShipmentStatus.IN_TRANSIT),
        ("48000", "Arrived", None, ShipmentStatus.AT_OFFICE),
        ("41000", "Delivered", None, ShipmentStatus.RECEIVED),
        ("20900", "Повертається відправнику", None, ShipmentStatus.RETURNED),
        ("31999", "Sorting", None, ShipmentStatus.IN_TRANSIT),
    ],
)
def test_ukrposhta_status_mapping(event, name, reason, expected):
    assert map_up_event(event, name, reason) == expected


@respx.mock
async def test_nova_poshta_client_sends_batch_and_parses(clients):
    route = respx.post(NP_URL).mock(
        return_value=np_response(
            np_row("111", "7", "Arrived", ActualDeliveryDate="2026-12-01 10:30:00"),
            np_row("222", "3", "Not found"),
        )
    )
    client = clients["nova_poshta"]
    results = await client.track([TrackingRequest("111", "380671234567"), TrackingRequest("222"), TrackingRequest("333")])

    body = json.loads(route.calls.last.request.content)
    assert body["apiKey"] == "test-np-key"
    assert body["calledMethod"] == "getStatusDocuments"
    assert body["methodProperties"]["Documents"][0] == {"DocumentNumber": "111", "Phone": "380671234567"}
    assert results["111"].status == ShipmentStatus.AT_OFFICE
    assert results["111"].occurred_at.isoformat() == "2026-12-01T10:30:00+02:00"
    assert results["222"].found is False
    assert results["333"].found is False


@respx.mock
async def test_nova_poshta_client_raises_on_api_error(clients):
    respx.post(NP_URL).mock(return_value=httpx.Response(200, json={"success": False, "errors": ["limit"]}))
    with pytest.raises(CarrierError):
        await clients["nova_poshta"].track([TrackingRequest("111")])


@respx.mock
async def test_nova_poshta_client_raises_on_network_error(clients):
    respx.post(NP_URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(CarrierError):
        await clients["nova_poshta"].track([TrackingRequest("111")])


@respx.mock
async def test_ukrposhta_client_sends_batch_and_parses(clients):
    route = respx.post(UP_URL).mock(
        return_value=httpx.Response(200, json=[up_row("0500100000001", "48000", "Arrived", "2026-12-02T09:00:00")])
    )
    results = await clients["ukrposhta"].track(
        [TrackingRequest("0500100000001"), TrackingRequest("0500100000002")]
    )

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer test-up-token"
    assert json.loads(request.content) == ["0500100000001", "0500100000002"]
    assert results["0500100000001"].status == ShipmentStatus.AT_OFFICE
    assert results["0500100000002"].found is False
