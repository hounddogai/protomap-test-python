"""Settle cohort id: reads acme.analytics.v1.CohortValidationService/ScoreCohort and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_validation_service_pb2 as analytics_v1_cohort_validation_service_pb2
from acme.analytics.v1 import cohort_validation_service_pb2_grpc as analytics_v1_cohort_validation_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import household_query_service_pb2 as customers_v1_household_query_service_pb2
from acme.customers.v1 import household_query_service_pb2_grpc as customers_v1_household_query_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2 as recommendations_v1_recommendation_set_workflow_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2_grpc as recommendations_v1_recommendation_set_workflow_service_pb2_grpc,
)
from acme.travel.v1 import travel_pb2 as travel_v1_travel_pb2
from acme.travel.v1 import trip_calculation_service_pb2 as travel_v1_trip_calculation_service_pb2
from acme.travel.v1 import trip_calculation_service_pb2_grpc as travel_v1_trip_calculation_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettleCohortIdRecord:
    """What settle_cohort_id keeps of each ScoreCohort response."""

    correlation_id: str
    description: str
    message: str
    status: str


class SettleCohortIdSink(Protocol):
    """Where settle_cohort_id hands each record."""

    async def write(self, record: SettleCohortIdRecord) -> None: ...


class SettleCohortIdTripCalculation:
    """Writes records to acme.travel.v1.TripCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = travel_v1_trip_calculation_service_pb2_grpc.TripCalculationServiceStub(channel)

    async def write(self, record: SettleCohortIdRecord) -> None:
        await self.stub.CompareTripOptions(
            travel_v1_trip_calculation_service_pb2.CompareTripOptionsRequest(
                reason=record.description,
                trip=travel_v1_travel_pb2.Trip(trip_id=record.correlation_id),
                trip_id=record.message,
            ),
            timeout=30,
        )


class SettleCohortIdRecommendationSetWorkflow:
    """Hands records to acme.recommendations.v1.RecommendationSetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_workflow_service_pb2_grpc.RecommendationSetWorkflowServiceStub(
            channel,
        )

    async def write(self, record: SettleCohortIdRecord) -> None:
        await self.stub.InspectRecommendationSetWorkflow(
            recommendations_v1_recommendation_set_workflow_service_pb2.InspectRecommendationSetWorkflowRequest(
                recommendation_set_id=record.message,
            ),
            timeout=30,
        )


class SettleCohortIdHouseholdQuery:
    """Writes records to acme.customers.v1.HouseholdQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_query_service_pb2_grpc.HouseholdQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: SettleCohortIdRecord) -> None:
        await self.stub.SuggestHouseholds(
            customers_v1_household_query_service_pb2.SuggestHouseholdsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.description),
            ),
            timeout=30,
        )


class SettleCohortIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: SettleCohortIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def settle_cohort_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.CohortValidationService/ScoreCohort and hands what it keeps to the sink of its kind."""
    reader = analytics_v1_cohort_validation_service_pb2_grpc.CohortValidationServiceStub(channel)
    got = await reader.ScoreCohort(
        analytics_v1_cohort_validation_service_pb2.ScoreCohortRequest(cohort_id="primary-settle-cohort-id"),
        timeout=30,
    )
    row = SettleCohortIdRecord(
        correlation_id=got.result.correlation_id,
        description=normalize(got.cohort.description),
        message=got.result.message,
        status=got.result.status,
    )
    await deliver_settle_cohort_id(channel, "household-query", row)


async def deliver_settle_cohort_id(channel: grpc.aio.Channel, kind: str, record: SettleCohortIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: SettleCohortIdSink
    match kind:
        case "trip-calculation":
            sink = SettleCohortIdTripCalculation(channel)
        case "recommendation-set-workflow":
            sink = SettleCohortIdRecommendationSetWorkflow(channel)
        case "household-query":
            sink = SettleCohortIdHouseholdQuery(channel)
        case _:
            sink = SettleCohortIdLogOnly()
    await sink.write(record)
