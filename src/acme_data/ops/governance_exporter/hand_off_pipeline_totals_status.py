"""Hand off pipeline totals status: reads acme.pipelines.v1.PipelineReportingService/CountPipelineTotals and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.media.v1 import media_pb2 as media_v1_media_pb2
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2 as modelregistry_v1_registered_model_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2_grpc as modelregistry_v1_registered_model_lifecycle_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_reporting_service_pb2 as pipelines_v1_pipeline_reporting_service_pb2
from acme.pipelines.v1 import pipeline_reporting_service_pb2_grpc as pipelines_v1_pipeline_reporting_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_approval_service_pb2 as recommendations_v1_recommendation_model_approval_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_approval_service_pb2_grpc as recommendations_v1_recommendation_model_approval_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HandOffPipelineTotalsStatusRecord:
    """What hand_off_pipeline_totals_status keeps of each CountPipelineTotals response."""

    status: str
    correlation_id: str
    message: str


class HandOffPipelineTotalsStatusSink(Protocol):
    """Where hand_off_pipeline_totals_status hands each record."""

    async def write(self, record: HandOffPipelineTotalsStatusRecord) -> None: ...


class HandOffPipelineTotalsStatusMediaAssetCalculation:
    """Hands records to acme.media.v1.MediaAssetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)

    async def write(self, record: HandOffPipelineTotalsStatusRecord) -> None:
        await self.stub.SimulateMediaAsset(
            media_v1_media_asset_calculation_service_pb2.SimulateMediaAssetRequest(
                media_asset=media_v1_media_pb2.MediaAsset(code=record.status, media_asset_id=record.correlation_id),
                details=media_v1_media_asset_calculation_service_pb2.SimulateMediaAssetRequest.Details(
                    currency_code=record.message,
                ),
            ),
            timeout=30,
        )


class HandOffPipelineTotalsStatusRegisteredModelLifecycle:
    """Writes records to acme.modelregistry.v1.RegisteredModelLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_lifecycle_service_pb2_grpc.RegisteredModelLifecycleServiceStub(
            channel,
        )

    async def write(self, record: HandOffPipelineTotalsStatusRecord) -> None:
        await self.stub.ExpireRegisteredModel(
            modelregistry_v1_registered_model_lifecycle_service_pb2.ExpireRegisteredModelRequest(
                reason=record.status,
                registered_model_id=record.correlation_id,
                details=modelregistry_v1_registered_model_lifecycle_service_pb2.ExpireRegisteredModelRequest.Details(
                    reason_code=record.message,
                ),
            ),
            timeout=30,
        )


class HandOffPipelineTotalsStatusRecommendationModelApproval:
    """Hands records to acme.recommendations.v1.RecommendationModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_approval_service_pb2_grpc.RecommendationModelApprovalServiceStub(
            channel,
        )

    @retry_transient
    async def write(self, record: HandOffPipelineTotalsStatusRecord) -> None:
        await self.stub.CommentRecommendationModelApproval(
            recommendations_v1_recommendation_model_approval_service_pb2.CommentRecommendationModelApprovalRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(name=record.message),
            ),
            timeout=30,
        )


class HandOffPipelineTotalsStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: HandOffPipelineTotalsStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def hand_off_pipeline_totals_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineReportingService/CountPipelineTotals and hands what it keeps to the sink of
    its kind.
    """
    origin = pipelines_v1_pipeline_reporting_service_pb2_grpc.PipelineReportingServiceStub(channel)
    reply = await origin.CountPipelineTotals(
        pipelines_v1_pipeline_reporting_service_pb2.CountPipelineTotalsRequest(order_by="default-hand-off-pipeline-totals-status"),
        timeout=30,
    )
    entry = HandOffPipelineTotalsStatusRecord(
        status=reply.result.status,
        correlation_id=reply.result.correlation_id,
        message=reply.result.message,
    )
    await dispatch_hand_off_pipeline_totals_status(channel, "recommendation-model-approval", entry)


async def dispatch_hand_off_pipeline_totals_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffPipelineTotalsStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = HandOffPipelineTotalsStatusLogOnly().write
    if kind == "media-asset-calculation":
        write = HandOffPipelineTotalsStatusMediaAssetCalculation(channel).write
    elif kind == "registered-model-lifecycle":
        write = HandOffPipelineTotalsStatusRegisteredModelLifecycle(channel).write
    elif kind == "recommendation-model-approval":
        write = HandOffPipelineTotalsStatusRecommendationModelApproval(channel).write
    await write(record)
