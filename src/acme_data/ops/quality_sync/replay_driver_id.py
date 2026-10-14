"""Replay driver id: reads acme.drivers.v1.DriverQueryService/LookupDriver and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.drivers.v1 import driver_query_service_pb2 as drivers_v1_driver_query_service_pb2
from acme.drivers.v1 import driver_query_service_pb2_grpc as drivers_v1_driver_query_service_pb2_grpc
from acme.lineage.v1 import impact_workflow_service_pb2 as lineage_v1_impact_workflow_service_pb2
from acme.lineage.v1 import impact_workflow_service_pb2_grpc as lineage_v1_impact_workflow_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2 as modelregistry_v1_registered_model_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2_grpc as modelregistry_v1_registered_model_approval_service_pb2_grpc,
)
from acme.ratelimiting.v1 import rate_limit_query_service_pb2 as ratelimiting_v1_rate_limit_query_service_pb2
from acme.ratelimiting.v1 import rate_limit_query_service_pb2_grpc as ratelimiting_v1_rate_limit_query_service_pb2_grpc
from acme.recommendations.v1 import recommendation_set_service_pb2 as recommendations_v1_recommendation_set_service_pb2
from acme.recommendations.v1 import (
    recommendation_set_service_pb2_grpc as recommendations_v1_recommendation_set_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2


@dataclass(frozen=True)
class ReplayDriverIdRecord:
    """What replay_driver_id keeps of each LookupDriver response."""

    correlation_id: str
    message: str
    driver_id: str


class ReplayDriverIdTarget(Protocol):
    """Where replay_driver_id hands each record."""

    async def deliver(self, record: ReplayDriverIdRecord) -> None: ...


class ReplayDriverIdRateLimitQuery:
    """Passes records to acme.ratelimiting.v1.RateLimitQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_query_service_pb2_grpc.RateLimitQueryServiceStub(channel)

    async def deliver(self, record: ReplayDriverIdRecord) -> None:
        await self.stub.PeekRateLimit(
            ratelimiting_v1_rate_limit_query_service_pb2.PeekRateLimitRequest(
                rate_limit_id=record.driver_id,
            ),
            timeout=15,
        )


class ReplayDriverIdRecommendationSet:
    """Writes records to acme.recommendations.v1.RecommendationSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_service_pb2_grpc.RecommendationSetServiceStub(channel)

    async def deliver(self, record: ReplayDriverIdRecord) -> None:
        await self.stub.CloneRecommendationSet(
            recommendations_v1_recommendation_set_service_pb2.CloneRecommendationSetRequest(
                recommendation_set=recommendations_v1_recommendations_pb2.RecommendationSet(
                    notes=record.message,
                    recommendation_set_id=record.driver_id,
                ),
                request_id=record.correlation_id,
            ),
            timeout=15,
        )


class ReplayDriverIdRegisteredModelApproval:
    """Passes records to acme.modelregistry.v1.RegisteredModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_approval_service_pb2_grpc.RegisteredModelApprovalServiceStub(
            channel,
        )

    async def deliver(self, record: ReplayDriverIdRecord) -> None:
        await self.stub.RecallRegisteredModel(
            modelregistry_v1_registered_model_approval_service_pb2.RecallRegisteredModelRequest(
                registered_model_id=record.correlation_id,
                details=modelregistry_v1_registered_model_approval_service_pb2.RecallRegisteredModelRequest.Details(
                    approver_email=record.driver_id,
                ),
                reason=record.message,
            ),
            timeout=15,
        )


class ReplayDriverIdImpactWorkflow:
    """Passes records to acme.lineage.v1.ImpactWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_workflow_service_pb2_grpc.ImpactWorkflowServiceStub(channel)

    async def deliver(self, record: ReplayDriverIdRecord) -> None:
        await self.stub.InspectImpactWorkflow(
            lineage_v1_impact_workflow_service_pb2.InspectImpactWorkflowRequest(
                impact_id=record.driver_id,
            ),
            timeout=15,
        )


async def replay_driver_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.drivers.v1.DriverQueryService/LookupDriver and hands what it keeps to the sink of its kind."""
    upstream = drivers_v1_driver_query_service_pb2_grpc.DriverQueryServiceStub(channel)
    got = await upstream.LookupDriver(
        drivers_v1_driver_query_service_pb2.LookupDriverRequest(driver_id="current-replay-driver-id"),
        timeout=15,
    )
    record = ReplayDriverIdRecord(
        correlation_id=got.result.correlation_id,
        message=got.result.message,
        driver_id=got.driver.driver_id,
    )
    await act_on_replay_driver_id(channel, "registered-model-approval", record)


async def act_on_replay_driver_id(channel: grpc.aio.Channel, kind: str, record: ReplayDriverIdRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "rate-limit-query": lambda: ReplayDriverIdRateLimitQuery(channel).deliver(record),
        "recommendation-set": lambda: ReplayDriverIdRecommendationSet(channel).deliver(record),
        "registered-model-approval": lambda: ReplayDriverIdRegisteredModelApproval(channel).deliver(record),
        "impact-workflow": lambda: ReplayDriverIdImpactWorkflow(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
