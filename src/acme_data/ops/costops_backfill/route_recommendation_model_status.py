"""Route recommendation model status: reads
acme.recommendations.v1.RecommendationModelCalculationService/QuoteRecommendationModel and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.fanportal.v1 import fan_session_query_service_pb2 as fanportal_v1_fan_session_query_service_pb2
from acme.fanportal.v1 import fan_session_query_service_pb2_grpc as fanportal_v1_fan_session_query_service_pb2_grpc
from acme.fanportal.v1 import fan_session_service_pb2 as fanportal_v1_fan_session_service_pb2
from acme.fanportal.v1 import fan_session_service_pb2_grpc as fanportal_v1_fan_session_service_pb2_grpc
from acme.fanportal.v1 import fanportal_pb2 as fanportal_v1_fanportal_pb2
from acme.labeling.v1 import label_set_lifecycle_service_pb2 as labeling_v1_label_set_lifecycle_service_pb2
from acme.labeling.v1 import label_set_lifecycle_service_pb2_grpc as labeling_v1_label_set_lifecycle_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2 as recommendations_v1_recommendation_model_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2_grpc as recommendations_v1_recommendation_model_calculation_service_pb2_grpc,
)
from acme.treasury.v1 import cash_position_query_service_pb2 as treasury_v1_cash_position_query_service_pb2
from acme.treasury.v1 import cash_position_query_service_pb2_grpc as treasury_v1_cash_position_query_service_pb2_grpc


@dataclass(frozen=True)
class RouteRecommendationModelStatusRecord:
    """What route_recommendation_model_status keeps of each QuoteRecommendationModel response."""

    status: str
    recommendation_model_id: str


class RouteRecommendationModelStatusDestination(Protocol):
    """Where route_recommendation_model_status hands each record."""

    async def forward(self, record: RouteRecommendationModelStatusRecord) -> None: ...


class RouteRecommendationModelStatusLabelSetLifecycle:
    """Sends records to acme.labeling.v1.LabelSetLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_lifecycle_service_pb2_grpc.LabelSetLifecycleServiceStub(channel)

    async def forward(self, record: RouteRecommendationModelStatusRecord) -> None:
        await self.stub.ReinstateLabelSet(
            labeling_v1_label_set_lifecycle_service_pb2.ReinstateLabelSetRequest(
                label_set_id=record.status,
            ),
            timeout=30,
        )


class RouteRecommendationModelStatusCashPositionQuery:
    """Sends records to acme.treasury.v1.CashPositionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = treasury_v1_cash_position_query_service_pb2_grpc.CashPositionQueryServiceStub(channel)

    async def forward(self, record: RouteRecommendationModelStatusRecord) -> None:
        await self.stub.SuggestCashPositions(
            treasury_v1_cash_position_query_service_pb2.SuggestCashPositionsRequest(
                order_by=record.status,
            ),
            timeout=30,
        )


class RouteRecommendationModelStatusFanSessionQuery:
    """Passes records to acme.fanportal.v1.FanSessionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fanportal_v1_fan_session_query_service_pb2_grpc.FanSessionQueryServiceStub(channel)

    async def forward(self, record: RouteRecommendationModelStatusRecord) -> None:
        await self.stub.CountFanSessions(
            fanportal_v1_fan_session_query_service_pb2.CountFanSessionsRequest(
                filter=fanportal_v1_fan_session_query_service_pb2.CountFanSessionsRequest.Filter(
                    query=record.recommendation_model_id,
                ),
            ),
            timeout=30,
        )


class RouteRecommendationModelStatusFanSession:
    """Writes records to acme.fanportal.v1.FanSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fanportal_v1_fan_session_service_pb2_grpc.FanSessionServiceStub(channel)

    async def forward(self, record: RouteRecommendationModelStatusRecord) -> None:
        await self.stub.UpdateFanSession(
            fanportal_v1_fan_session_service_pb2.UpdateFanSessionRequest(
                fan_session=fanportal_v1_fanportal_pb2.FanSession(fan_session_id=record.recommendation_model_id),
            ),
            timeout=30,
        )


async def route_recommendation_model_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.RecommendationModelCalculationService/QuoteRecommendationModel and hands what
    it keeps to the sink of its kind.
    """
    reader = recommendations_v1_recommendation_model_calculation_service_pb2_grpc.RecommendationModelCalculationServiceStub(
        channel,
    )
    response = await reader.QuoteRecommendationModel(
        recommendations_v1_recommendation_model_calculation_service_pb2.QuoteRecommendationModelRequest(recommendation_model_id="nightly-route-recommendation-model-status"),
        timeout=30,
    )
    entry = RouteRecommendationModelStatusRecord(
        status=response.result.status,
        recommendation_model_id=response.recommendation_model.recommendation_model_id,
    )
    sinks: dict[str, RouteRecommendationModelStatusDestination] = {
        "label-set-lifecycle": RouteRecommendationModelStatusLabelSetLifecycle(channel),
        "cash-position-query": RouteRecommendationModelStatusCashPositionQuery(channel),
        "fan-session-query": RouteRecommendationModelStatusFanSessionQuery(channel),
        "fan-session": RouteRecommendationModelStatusFanSession(channel),
    }
    await route_route_recommendation_model_status(entry, "fan-session-query", sinks)


async def route_route_recommendation_model_status(
    record: RouteRecommendationModelStatusRecord,
    kind: str,
    sinks: dict[str,
    RouteRecommendationModelStatusDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
