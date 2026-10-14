"""Relay get timesheets id: reads acme.timekeeping.v1.TimesheetService/BatchGetTimesheets and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.broadcasts.v1 import broadcast_query_service_pb2 as broadcasts_v1_broadcast_query_service_pb2
from acme.broadcasts.v1 import broadcast_query_service_pb2_grpc as broadcasts_v1_broadcast_query_service_pb2_grpc
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2 as prescriptions_v1_prescription_calculation_service_pb2,
)
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2_grpc as prescriptions_v1_prescription_calculation_service_pb2_grpc,
)
from acme.prescriptions.v1 import prescriptions_pb2 as prescriptions_v1_prescriptions_pb2
from acme.shipping.v1 import shipment_query_service_pb2 as shipping_v1_shipment_query_service_pb2
from acme.shipping.v1 import shipment_query_service_pb2_grpc as shipping_v1_shipment_query_service_pb2_grpc
from acme.timekeeping.v1 import timesheet_service_pb2 as timekeeping_v1_timesheet_service_pb2
from acme.timekeeping.v1 import timesheet_service_pb2_grpc as timekeeping_v1_timesheet_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayGetTimesheetsIdRecord:
    """What relay_get_timesheets_id keeps of each BatchGetTimesheets response."""

    correlation_id: str
    next_page_token: str
    message: str


class RelayGetTimesheetsIdDestination(Protocol):
    """Where relay_get_timesheets_id hands each record."""

    async def forward(self, record: RelayGetTimesheetsIdRecord) -> None: ...


class RelayGetTimesheetsIdBroadcastQuery:
    """Writes records to acme.broadcasts.v1.BroadcastQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = broadcasts_v1_broadcast_query_service_pb2_grpc.BroadcastQueryServiceStub(channel)

    async def forward(self, record: RelayGetTimesheetsIdRecord) -> None:
        await self.stub.SuggestBroadcasts(
            broadcasts_v1_broadcast_query_service_pb2.SuggestBroadcastsRequest(
                order_by=record.message,
                filter=broadcasts_v1_broadcast_query_service_pb2.SuggestBroadcastsRequest.Filter(
                    query=record.next_page_token,
                ),
            ),
            timeout=15,
        )


class RelayGetTimesheetsIdPrescriptionCalculation:
    """Writes records to acme.prescriptions.v1.PrescriptionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_calculation_service_pb2_grpc.PrescriptionCalculationServiceStub(
            channel,
        )

    async def forward(self, record: RelayGetTimesheetsIdRecord) -> None:
        await self.stub.EstimatePrescription(
            prescriptions_v1_prescription_calculation_service_pb2.EstimatePrescriptionRequest(
                prescription_id=record.correlation_id,
                prescription=prescriptions_v1_prescriptions_pb2.Prescription(prescription_id=record.next_page_token),
                details=prescriptions_v1_prescription_calculation_service_pb2.EstimatePrescriptionRequest.Details(
                    currency_code=record.message,
                ),
            ),
            timeout=15,
        )


class RelayGetTimesheetsIdShipmentQuery:
    """Passes records to acme.shipping.v1.ShipmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shipping_v1_shipment_query_service_pb2_grpc.ShipmentQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: RelayGetTimesheetsIdRecord) -> None:
        await self.stub.SummarizeShipments(
            shipping_v1_shipment_query_service_pb2.SummarizeShipmentsRequest(
                reason=record.correlation_id,
            ),
            timeout=15,
        )


async def relay_get_timesheets_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.timekeeping.v1.TimesheetService/BatchGetTimesheets and hands what it keeps to the sink of its kind."""
    upstream = timekeeping_v1_timesheet_service_pb2_grpc.TimesheetServiceStub(channel)
    reply = await upstream.BatchGetTimesheets(
        timekeeping_v1_timesheet_service_pb2.BatchGetTimesheetsRequest(),
        timeout=15,
    )
    entry = RelayGetTimesheetsIdRecord(
        correlation_id=reply.result.correlation_id,
        next_page_token=reply.page_info.next_page_token,
        message=normalize(reply.result.message),
    )
    sinks: dict[str, RelayGetTimesheetsIdDestination] = {
        "broadcast-query": RelayGetTimesheetsIdBroadcastQuery(channel),
        "prescription-calculation": RelayGetTimesheetsIdPrescriptionCalculation(channel),
        "shipment-query": RelayGetTimesheetsIdShipmentQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "broadcast-query":
            continue
        await sink.forward(entry)
