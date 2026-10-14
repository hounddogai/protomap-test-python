"""Hand off deployment message: reads acme.modelregistry.v1.DeploymentValidationService/PreviewDeployment and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_query_service_pb2 as analytics_v1_analytics_event_query_service_pb2
from acme.analytics.v1 import (
    analytics_event_query_service_pb2_grpc as analytics_v1_analytics_event_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2 as modelregistry_v1_deployment_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2_grpc as modelregistry_v1_deployment_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_query_service_pb2 as pipelines_v1_pipeline_query_service_pb2
from acme.pipelines.v1 import pipeline_query_service_pb2_grpc as pipelines_v1_pipeline_query_service_pb2_grpc
from acme.telehealth.v1 import telehealth_pb2 as telehealth_v1_telehealth_pb2
from acme.telehealth.v1 import video_visit_service_pb2 as telehealth_v1_video_visit_service_pb2
from acme.telehealth.v1 import video_visit_service_pb2_grpc as telehealth_v1_video_visit_service_pb2_grpc


@dataclass(frozen=True)
class HandOffDeploymentMessageRecord:
    """What hand_off_deployment_message keeps of each PreviewDeployment response."""

    message: str
    title: str
    deployment_id: str


class HandOffDeploymentMessageSink(Protocol):
    """Where hand_off_deployment_message hands each record."""

    async def send(self, record: HandOffDeploymentMessageRecord) -> None: ...


class HandOffDeploymentMessageVideoVisit:
    """Sends records to acme.telehealth.v1.VideoVisitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_service_pb2_grpc.VideoVisitServiceStub(channel)

    async def send(self, record: HandOffDeploymentMessageRecord) -> None:
        await self.stub.UpdateVideoVisit(
            telehealth_v1_video_visit_service_pb2.UpdateVideoVisitRequest(
                video_visit=telehealth_v1_telehealth_pb2.VideoVisit(
                    video_visit_id=record.deployment_id,
                    title=record.title,
                ),
            ),
            timeout=15,
        )


class HandOffDeploymentMessagePipelineQuery:
    """Sends records to acme.pipelines.v1.PipelineQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_query_service_pb2_grpc.PipelineQueryServiceStub(channel)

    async def send(self, record: HandOffDeploymentMessageRecord) -> None:
        await self.stub.SuggestPipelines(
            pipelines_v1_pipeline_query_service_pb2.SuggestPipelinesRequest(
                filter=pipelines_v1_pipeline_query_service_pb2.SuggestPipelinesRequest.Filter(
                    query=record.deployment_id,
                    owner_id=record.message,
                ),
            ),
            timeout=15,
        )


class HandOffDeploymentMessageAnalyticsEventQuery:
    """Writes records to acme.analytics.v1.AnalyticsEventQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_event_query_service_pb2_grpc.AnalyticsEventQueryServiceStub(channel)

    async def send(self, record: HandOffDeploymentMessageRecord) -> None:
        await self.stub.CountAnalyticsEvents(
            analytics_v1_analytics_event_query_service_pb2.CountAnalyticsEventsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=15,
        )


async def hand_off_deployment_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentValidationService/PreviewDeployment and hands what it keeps to the sink
    of its kind.
    """
    origin = modelregistry_v1_deployment_validation_service_pb2_grpc.DeploymentValidationServiceStub(channel)
    found = await origin.PreviewDeployment(
        modelregistry_v1_deployment_validation_service_pb2.PreviewDeploymentRequest(reason="nightly-hand-off-deployment-message"),
        timeout=15,
    )
    record = HandOffDeploymentMessageRecord(
        message=found.result.message,
        title=found.deployment.title,
        deployment_id=found.deployment.deployment_id,
    )
    sinks: dict[str, HandOffDeploymentMessageSink] = {
        "video-visit": HandOffDeploymentMessageVideoVisit(channel),
        "pipeline-query": HandOffDeploymentMessagePipelineQuery(channel),
        "analytics-event-query": HandOffDeploymentMessageAnalyticsEventQuery(channel),
    }
    sink = sinks.get(os.environ.get("HAND_OFF_DEPLOYMENT_MESSAGE_TARGET", ""))
    if sink is None:
        return
    await sink.send(record)
