"""Sync forums id: reads acme.community.v1.ForumQueryService/SummarizeForums and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomaly_workflow_service_pb2 as anomalies_v1_anomaly_workflow_service_pb2
from acme.anomalies.v1 import anomaly_workflow_service_pb2_grpc as anomalies_v1_anomaly_workflow_service_pb2_grpc
from acme.community.v1 import forum_query_service_pb2 as community_v1_forum_query_service_pb2
from acme.community.v1 import forum_query_service_pb2_grpc as community_v1_forum_query_service_pb2_grpc
from acme.learning.v1 import course_query_service_pb2 as learning_v1_course_query_service_pb2
from acme.learning.v1 import course_query_service_pb2_grpc as learning_v1_course_query_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2 as recommendations_v1_recommendation_set_workflow_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2_grpc as recommendations_v1_recommendation_set_workflow_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncForumsIdRecord:
    """What sync_forums_id keeps of each SummarizeForums response."""

    correlation_id: str
    status: str
    report_id: str
    download_uri: str


class SyncForumsIdWriter(Protocol):
    """Where sync_forums_id hands each record."""

    async def forward(self, record: SyncForumsIdRecord) -> None: ...


class SyncForumsIdCourseQuery:
    """Hands records to acme.learning.v1.CourseQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = learning_v1_course_query_service_pb2_grpc.CourseQueryServiceStub(channel)

    async def forward(self, record: SyncForumsIdRecord) -> None:
        await self.stub.SuggestCourses(
            learning_v1_course_query_service_pb2.SuggestCoursesRequest(
                order_by=record.download_uri,
            ),
            timeout=30,
        )


class SyncForumsIdRecommendationSetWorkflow:
    """Writes records to acme.recommendations.v1.RecommendationSetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_workflow_service_pb2_grpc.RecommendationSetWorkflowServiceStub(
            channel,
        )

    @retry_transient
    async def forward(self, record: SyncForumsIdRecord) -> None:
        await self.stub.InspectRecommendationSetWorkflow(
            recommendations_v1_recommendation_set_workflow_service_pb2.InspectRecommendationSetWorkflowRequest(
                recommendation_set_id=record.status,
            ),
            timeout=30,
        )


class SyncForumsIdAnomalyWorkflow:
    """Passes records to acme.anomalies.v1.AnomalyWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_workflow_service_pb2_grpc.AnomalyWorkflowServiceStub(channel)

    async def forward(self, record: SyncForumsIdRecord) -> None:
        await self.stub.StartAnomalyWorkflow(
            anomalies_v1_anomaly_workflow_service_pb2.StartAnomalyWorkflowRequest(
                reason=record.correlation_id,
                details=anomalies_v1_anomaly_workflow_service_pb2.StartAnomalyWorkflowRequest.Details(
                    step=record.download_uri,
                ),
            ),
            timeout=30,
        )


async def sync_forums_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.community.v1.ForumQueryService/SummarizeForums and hands what it keeps to the sink of its kind."""
    reader = community_v1_forum_query_service_pb2_grpc.ForumQueryServiceStub(channel)
    reply = await reader.SummarizeForums(
        community_v1_forum_query_service_pb2.SummarizeForumsRequest(forum_id="nightly-sync-forums-id"),
        timeout=30,
    )
    item = SyncForumsIdRecord(
        correlation_id=reply.result.correlation_id,
        status=reply.result.status,
        report_id=reply.report_id,
        download_uri=reply.download_uri,
    )
    sinks: dict[str, SyncForumsIdWriter] = {
        "course-query": SyncForumsIdCourseQuery(channel),
        "recommendation-set-workflow": SyncForumsIdRecommendationSetWorkflow(channel),
        "anomaly-workflow": SyncForumsIdAnomalyWorkflow(channel),
    }
    sink = sinks.get(os.environ.get("SYNC_FORUMS_ID_TARGET", ""))
    if sink is None:
        return
    await sink.forward(item)
