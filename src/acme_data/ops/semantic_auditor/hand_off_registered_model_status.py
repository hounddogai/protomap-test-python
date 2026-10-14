"""Hand off registered model status: reads acme.modelregistry.v1.RegisteredModelQueryService/LookupRegisteredModel
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import (
    dataset_version_validation_service_pb2 as datasets_v1_dataset_version_validation_service_pb2,
)
from acme.datasets.v1 import (
    dataset_version_validation_service_pb2_grpc as datasets_v1_dataset_version_validation_service_pb2_grpc,
)
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.modelregistry.v1 import (
    registered_model_query_service_pb2 as modelregistry_v1_registered_model_query_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_query_service_pb2_grpc as modelregistry_v1_registered_model_query_service_pb2_grpc,
)
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2 as telematics_v1_telemetry_reading_calculation_service_pb2,
)
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2_grpc as telematics_v1_telemetry_reading_calculation_service_pb2_grpc,
)
from acme.ticketing.v1 import ticket_service_pb2 as ticketing_v1_ticket_service_pb2
from acme.ticketing.v1 import ticket_service_pb2_grpc as ticketing_v1_ticket_service_pb2_grpc


@dataclass(frozen=True)
class HandOffRegisteredModelStatusRecord:
    """What hand_off_registered_model_status keeps of each LookupRegisteredModel response."""

    status: str
    code: str
    name: str


class HandOffRegisteredModelStatusWriter(Protocol):
    """Where hand_off_registered_model_status hands each record."""

    async def write(self, record: HandOffRegisteredModelStatusRecord) -> None: ...


class HandOffRegisteredModelStatusDatasetVersionValidation:
    """Writes records to acme.datasets.v1.DatasetVersionValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_validation_service_pb2_grpc.DatasetVersionValidationServiceStub(channel)

    async def write(self, record: HandOffRegisteredModelStatusRecord) -> None:
        await self.stub.LintDatasetVersions(
            datasets_v1_dataset_version_validation_service_pb2.LintDatasetVersionsRequest(
                dataset_version=datasets_v1_datasets_pb2.DatasetVersion(
                    source=record.code,
                    dataset_version_id=record.name,
                ),
            ),
            timeout=5,
        )


class HandOffRegisteredModelStatusTicket:
    """Writes records to acme.ticketing.v1.TicketService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ticketing_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)

    async def write(self, record: HandOffRegisteredModelStatusRecord) -> None:
        await self.stub.SearchTickets(
            ticketing_v1_ticket_service_pb2.SearchTicketsRequest(
                filter=ticketing_v1_ticket_service_pb2.SearchTicketsRequest.Filter(query=record.name),
            ),
            timeout=5,
        )


class HandOffRegisteredModelStatusTelemetryReadingCalculation:
    """Writes records to acme.telematics.v1.TelemetryReadingCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telematics_v1_telemetry_reading_calculation_service_pb2_grpc.TelemetryReadingCalculationServiceStub(
            channel,
        )

    async def write(self, record: HandOffRegisteredModelStatusRecord) -> None:
        await self.stub.EstimateTelemetryReading(
            telematics_v1_telemetry_reading_calculation_service_pb2.EstimateTelemetryReadingRequest(
                telemetry_reading_id=record.name,
            ),
            timeout=5,
        )


async def hand_off_registered_model_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelQueryService/LookupRegisteredModel and hands what it keeps to the
    sink of its kind.
    """
    source = modelregistry_v1_registered_model_query_service_pb2_grpc.RegisteredModelQueryServiceStub(channel)
    reply = await source.LookupRegisteredModel(
        modelregistry_v1_registered_model_query_service_pb2.LookupRegisteredModelRequest(registered_model_id="default-hand-off-registered-model-status"),
        timeout=5,
    )
    record = HandOffRegisteredModelStatusRecord(
        status=reply.result.status,
        code=reply.registered_model.code,
        name=reply.registered_model.name,
    )
    sinks: list[HandOffRegisteredModelStatusWriter] = [
        HandOffRegisteredModelStatusDatasetVersionValidation(channel),
        HandOffRegisteredModelStatusTicket(channel),
        HandOffRegisteredModelStatusTelemetryReadingCalculation(channel),
    ]
    await sinks[0].write(record)
