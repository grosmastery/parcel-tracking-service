from enum import StrEnum


class ShipmentStatus(StrEnum):
    CREATED = "created"
    IN_TRANSIT = "in_transit"
    AT_OFFICE = "at_office"
    RECEIVED = "received"
    RETURNED = "returned"


class Carrier(StrEnum):
    NOVA_POSHTA = "nova_poshta"
    UKRPOSHTA = "ukrposhta"


TERMINAL_STATUSES = frozenset({ShipmentStatus.RECEIVED, ShipmentStatus.RETURNED})

STATUS_LABELS = {
    ShipmentStatus.CREATED: "Created",
    ShipmentStatus.IN_TRANSIT: "In transit",
    ShipmentStatus.AT_OFFICE: "Arrived at pickup point",
    ShipmentStatus.RECEIVED: "Received",
    ShipmentStatus.RETURNED: "Refused / returned",
}
