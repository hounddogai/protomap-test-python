"""Carry data share totals message: reads acme.datahub.v1.DataShareReportingService/CountDataShareTotals and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_approval_service_pb2 as analytics_v1_cohort_approval_service_pb2
from acme.analytics.v1 import cohort_approval_service_pb2_grpc as analytics_v1_cohort_approval_service_pb2_grpc
from acme.datahub.v1 import data_share_reporting_service_pb2 as datahub_v1_data_share_reporting_service_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2_grpc as datahub_v1_data_share_reporting_service_pb2_grpc
from acme.recommendations.v1 import recommendation_set_service_pb2 as recommendations_v1_recommendation_set_service_pb2
from acme.recommendations.v1 import (
    recommendation_set_service_pb2_grpc as recommendations_v1_recommendation_set_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CarryDataShareTotalsMessageRecord:
    """What carry_data_share_totals_message keeps of each CountDataShareTotals response."""

    message: str
    correlation_id: str


class CarryDataShareTotalsMessageTarget(Protocol):
    """Where carry_data_share_totals_message hands each record."""

    async def send(self, record: CarryDataShareTotalsMessageRecord) -> None: ...


class CarryDataShareTotalsMessageRecommendationSet:
    """Hands records to acme.recommendations.v1.RecommendationSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_service_pb2_grpc.RecommendationSetServiceStub(channel)

    async def send(self, record: CarryDataShareTotalsMessageRecord) -> None:
        await self.stub.CreateRecommendationSet(
            recommendations_v1_recommendation_set_service_pb2.CreateRecommendationSetRequest(
                recommendation_set=recommendations_v1_recommendations_pb2.RecommendationSet(
                    recommendation_set_id=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class CarryDataShareTotalsMessageCohortApproval:
    """Writes records to acme.analytics.v1.CohortApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_approval_service_pb2_grpc.CohortApprovalServiceStub(channel)

    async def send(self, record: CarryDataShareTotalsMessageRecord) -> None:
        await self.stub.ApproveCohort(
            analytics_v1_cohort_approval_service_pb2.ApproveCohortRequest(
                reason=record.message,
            ),
            timeout=5,
        )


async def carry_data_share_totals_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.DataShareReportingService/CountDataShareTotals and hands what it keeps to the sink of
    its kind.
    """
    upstream = datahub_v1_data_share_reporting_service_pb2_grpc.DataShareReportingServiceStub(channel)
    response = await upstream.CountDataShareTotals(
        datahub_v1_data_share_reporting_service_pb2.CountDataShareTotalsRequest(order_by="primary-carry-data-share-totals-message"),
        timeout=5,
    )
    item = CarryDataShareTotalsMessageRecord(
        message=normalize(response.result.message),
        correlation_id=response.result.correlation_id,
    )
    sinks: dict[str, CarryDataShareTotalsMessageTarget] = {
        "recommendation-set": CarryDataShareTotalsMessageRecommendationSet(channel),
        "cohort-approval": CarryDataShareTotalsMessageCohortApproval(channel),
    }
    await route_carry_data_share_totals_message(item, "recommendation-set", sinks)


async def route_carry_data_share_totals_message(
    record: CarryDataShareTotalsMessageRecord,
    kind: str,
    sinks: dict[str,
    CarryDataShareTotalsMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
