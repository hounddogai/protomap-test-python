"""Forward trips message: reads acme.travel.v1.TripQueryService/SummarizeTrips and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import (
    consent_record_validation_service_pb2 as customers_v1_consent_record_validation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_validation_service_pb2_grpc as customers_v1_consent_record_validation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.lineage.v1 import lineage_edge_import_service_pb2 as lineage_v1_lineage_edge_import_service_pb2
from acme.lineage.v1 import lineage_edge_import_service_pb2_grpc as lineage_v1_lineage_edge_import_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.onboarding.v1 import onboarding_pb2 as onboarding_v1_onboarding_pb2
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2 as onboarding_v1_onboarding_plan_calculation_service_pb2,
)
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2_grpc as onboarding_v1_onboarding_plan_calculation_service_pb2_grpc,
)
from acme.travel.v1 import trip_query_service_pb2 as travel_v1_trip_query_service_pb2
from acme.travel.v1 import trip_query_service_pb2_grpc as travel_v1_trip_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ForwardTripsMessageRecord:
    """What forward_trips_message keeps of each SummarizeTrips response."""

    message: str
    correlation_id: str


class ForwardTripsMessageWriter(Protocol):
    """Where forward_trips_message hands each record."""

    async def write(self, record: ForwardTripsMessageRecord) -> None: ...


class ForwardTripsMessageLineageEdgeImport:
    """Writes records to acme.lineage.v1.LineageEdgeImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_import_service_pb2_grpc.LineageEdgeImportServiceStub(channel)

    async def write(self, record: ForwardTripsMessageRecord) -> None:
        await self.stub.RetryLineageEdgeImport(
            lineage_v1_lineage_edge_import_service_pb2.RetryLineageEdgeImportRequest(
                lineage_edge_id=record.message,
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(lineage_edge_id=record.correlation_id),
            ),
            timeout=10,
        )


class ForwardTripsMessageConsentRecordValidation:
    """Hands records to acme.customers.v1.ConsentRecordValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_validation_service_pb2_grpc.ConsentRecordValidationServiceStub(channel)

    @retry_transient
    async def write(self, record: ForwardTripsMessageRecord) -> None:
        await self.stub.ExplainConsentRecordDecision(
            customers_v1_consent_record_validation_service_pb2.ExplainConsentRecordDecisionRequest(
                consent_record=customers_v1_customers_pb2.ConsentRecord(kind=record.message),
            ),
            timeout=10,
        )


class ForwardTripsMessageOnboardingPlanCalculation:
    """Sends records to acme.onboarding.v1.OnboardingPlanCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = onboarding_v1_onboarding_plan_calculation_service_pb2_grpc.OnboardingPlanCalculationServiceStub(
            channel,
        )

    async def write(self, record: ForwardTripsMessageRecord) -> None:
        await self.stub.ExplainOnboardingPlanCalculation(
            onboarding_v1_onboarding_plan_calculation_service_pb2.ExplainOnboardingPlanCalculationRequest(
                details=onboarding_v1_onboarding_plan_calculation_service_pb2.ExplainOnboardingPlanCalculationRequest.Details(
                    locale=record.correlation_id,
                ),
                onboarding_plan=onboarding_v1_onboarding_pb2.OnboardingPlan(notes=record.message),
            ),
            timeout=10,
        )


async def forward_trips_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.travel.v1.TripQueryService/SummarizeTrips and hands what it keeps to the sink of its kind."""
    origin = travel_v1_trip_query_service_pb2_grpc.TripQueryServiceStub(channel)
    response = await origin.SummarizeTrips(
        travel_v1_trip_query_service_pb2.SummarizeTripsRequest(reason="nightly-forward-trips-message"),
        timeout=10,
    )
    record = ForwardTripsMessageRecord(
        message=response.result.message,
        correlation_id=response.result.correlation_id,
    )
    sinks: dict[str, ForwardTripsMessageWriter] = {
        "lineage-edge-import": ForwardTripsMessageLineageEdgeImport(channel),
        "consent-record-validation": ForwardTripsMessageConsentRecordValidation(channel),
        "onboarding-plan-calculation": ForwardTripsMessageOnboardingPlanCalculation(channel),
    }
    await route_forward_trips_message(record, "lineage-edge-import", sinks)


async def route_forward_trips_message(
    record: ForwardTripsMessageRecord,
    kind: str,
    sinks: dict[str,
    ForwardTripsMessageWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.write(record)
