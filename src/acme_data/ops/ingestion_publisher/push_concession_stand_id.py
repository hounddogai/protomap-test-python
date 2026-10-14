"""Push concession stand id: reads acme.concessions.v1.ConcessionStandQueryService/LookupConcessionStand and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.concessions.v1 import concession_stand_query_service_pb2 as concessions_v1_concession_stand_query_service_pb2
from acme.concessions.v1 import (
    concession_stand_query_service_pb2_grpc as concessions_v1_concession_stand_query_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.customers.v1 import household_workflow_service_pb2 as customers_v1_household_workflow_service_pb2
from acme.customers.v1 import household_workflow_service_pb2_grpc as customers_v1_household_workflow_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_set_approval_service_pb2 as recommendations_v1_recommendation_set_approval_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_approval_service_pb2_grpc as recommendations_v1_recommendation_set_approval_service_pb2_grpc,
)


@dataclass(frozen=True)
class PushConcessionStandIdRecord:
    """What push_concession_stand_id keeps of each LookupConcessionStand response."""

    concession_stand_id: str
    code: str


class PushConcessionStandIdSink(Protocol):
    """Where push_concession_stand_id hands each record."""

    async def deliver(self, record: PushConcessionStandIdRecord) -> None: ...


class PushConcessionStandIdHouseholdWorkflow:
    """Hands records to acme.customers.v1.HouseholdWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_workflow_service_pb2_grpc.HouseholdWorkflowServiceStub(channel)

    async def deliver(self, record: PushConcessionStandIdRecord) -> None:
        await self.stub.PauseHouseholdWorkflow(
            customers_v1_household_workflow_service_pb2.PauseHouseholdWorkflowRequest(
                household=customers_v1_customers_pb2.Household(parent_id=record.code),
                reason=record.concession_stand_id,
            ),
            timeout=15,
        )


class PushConcessionStandIdRecommendationSetApproval:
    """Hands records to acme.recommendations.v1.RecommendationSetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_approval_service_pb2_grpc.RecommendationSetApprovalServiceStub(
            channel,
        )

    async def deliver(self, record: PushConcessionStandIdRecord) -> None:
        await self.stub.EscalateRecommendationSet(
            recommendations_v1_recommendation_set_approval_service_pb2.EscalateRecommendationSetRequest(
                details=recommendations_v1_recommendation_set_approval_service_pb2.EscalateRecommendationSetRequest.Details(
                    approver_email=record.code,
                ),
            ),
            timeout=15,
        )


class PushConcessionStandIdAppointmentQuery:
    """Hands records to acme.appointments.v1.AppointmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)

    async def deliver(self, record: PushConcessionStandIdRecord) -> None:
        await self.stub.LookupAppointment(
            appointments_v1_appointment_query_service_pb2.LookupAppointmentRequest(
                appointment_id=record.code,
            ),
            timeout=15,
        )


async def push_concession_stand_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.concessions.v1.ConcessionStandQueryService/LookupConcessionStand and hands what it keeps to the
    sink of its kind.
    """
    upstream = concessions_v1_concession_stand_query_service_pb2_grpc.ConcessionStandQueryServiceStub(channel)
    response = await upstream.LookupConcessionStand(
        concessions_v1_concession_stand_query_service_pb2.LookupConcessionStandRequest(concession_stand_id="main-push-concession-stand-id"),
        timeout=15,
    )
    record = PushConcessionStandIdRecord(
        concession_stand_id=response.concession_stand.concession_stand_id,
        code=response.concession_stand.code,
    )
    sinks: dict[str, PushConcessionStandIdSink] = {
        "household-workflow": PushConcessionStandIdHouseholdWorkflow(channel),
        "recommendation-set-approval": PushConcessionStandIdRecommendationSetApproval(channel),
        "appointment-query": PushConcessionStandIdAppointmentQuery(channel),
    }
    await route_push_concession_stand_id(record, "household-workflow", sinks)


async def route_push_concession_stand_id(
    record: PushConcessionStandIdRecord,
    kind: str,
    sinks: dict[str,
    PushConcessionStandIdSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].deliver(record)
