"""Replay get job openings message: reads acme.recruiting.v1.JobOpeningService/BatchGetJobOpenings and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.helpdesk.v1 import helpdesk_pb2 as helpdesk_v1_helpdesk_pb2
from acme.helpdesk.v1 import ticket_calculation_service_pb2 as helpdesk_v1_ticket_calculation_service_pb2
from acme.helpdesk.v1 import ticket_calculation_service_pb2_grpc as helpdesk_v1_ticket_calculation_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_validation_service_pb2 as lineage_v1_lineage_edge_validation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_validation_service_pb2_grpc as lineage_v1_lineage_edge_validation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2 as prescriptions_v1_prescription_calculation_service_pb2,
)
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2_grpc as prescriptions_v1_prescription_calculation_service_pb2_grpc,
)
from acme.recruiting.v1 import job_opening_service_pb2 as recruiting_v1_job_opening_service_pb2
from acme.recruiting.v1 import job_opening_service_pb2_grpc as recruiting_v1_job_opening_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayGetJobOpeningsMessageRecord:
    """What replay_get_job_openings_message keeps of each BatchGetJobOpenings response."""

    message: str
    status: str
    next_page_token: str
    correlation_id: str


class ReplayGetJobOpeningsMessageDestination(Protocol):
    """Where replay_get_job_openings_message hands each record."""

    async def forward(self, record: ReplayGetJobOpeningsMessageRecord) -> None: ...


class ReplayGetJobOpeningsMessageLineageEdgeValidation:
    """Hands records to acme.lineage.v1.LineageEdgeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_validation_service_pb2_grpc.LineageEdgeValidationServiceStub(channel)

    async def forward(self, record: ReplayGetJobOpeningsMessageRecord) -> None:
        await self.stub.ExplainLineageEdgeDecision(
            lineage_v1_lineage_edge_validation_service_pb2.ExplainLineageEdgeDecisionRequest(
                lineage_edge_id=record.next_page_token,
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(
                    source=record.message,
                    correlation_id=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class ReplayGetJobOpeningsMessagePrescriptionCalculation:
    """Passes records to acme.prescriptions.v1.PrescriptionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_calculation_service_pb2_grpc.PrescriptionCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def forward(self, record: ReplayGetJobOpeningsMessageRecord) -> None:
        await self.stub.CalculatePrescription(
            prescriptions_v1_prescription_calculation_service_pb2.CalculatePrescriptionRequest(
                prescription_id=record.correlation_id,
                reason=record.next_page_token,
                details=prescriptions_v1_prescription_calculation_service_pb2.CalculatePrescriptionRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=30,
        )


class ReplayGetJobOpeningsMessageTicketCalculation:
    """Sends records to acme.helpdesk.v1.TicketCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = helpdesk_v1_ticket_calculation_service_pb2_grpc.TicketCalculationServiceStub(channel)

    async def forward(self, record: ReplayGetJobOpeningsMessageRecord) -> None:
        await self.stub.SimulateTicket(
            helpdesk_v1_ticket_calculation_service_pb2.SimulateTicketRequest(
                details=helpdesk_v1_ticket_calculation_service_pb2.SimulateTicketRequest.Details(
                    currency_code=record.message,
                ),
                ticket=helpdesk_v1_helpdesk_pb2.Ticket(subject=record.correlation_id),
                reason=record.next_page_token,
            ),
            timeout=30,
        )


async def replay_get_job_openings_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.recruiting.v1.JobOpeningService/BatchGetJobOpenings and hands what it keeps to the sink of its
    kind.
    """
    origin = recruiting_v1_job_opening_service_pb2_grpc.JobOpeningServiceStub(channel)
    found = await origin.BatchGetJobOpenings(
        recruiting_v1_job_opening_service_pb2.BatchGetJobOpeningsRequest(),
        timeout=30,
    )
    record = ReplayGetJobOpeningsMessageRecord(
        message=normalize(found.result.message),
        status=found.result.status,
        next_page_token=found.page_info.next_page_token,
        correlation_id=found.result.correlation_id,
    )
    sinks: dict[str, ReplayGetJobOpeningsMessageDestination] = {
        "lineage-edge-validation": ReplayGetJobOpeningsMessageLineageEdgeValidation(channel),
        "prescription-calculation": ReplayGetJobOpeningsMessagePrescriptionCalculation(channel),
        "ticket-calculation": ReplayGetJobOpeningsMessageTicketCalculation(channel),
    }
    await route_replay_get_job_openings_message(record, "lineage-edge-validation", sinks)


async def route_replay_get_job_openings_message(
    record: ReplayGetJobOpeningsMessageRecord,
    kind: str,
    sinks: dict[str,
    ReplayGetJobOpeningsMessageDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
