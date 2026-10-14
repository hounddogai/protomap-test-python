"""Hand off workspace events status: reads acme.datahub.v1.WorkspaceIntegrationService/ReplayWorkspaceEvents and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import (
    analytics_report_lifecycle_service_pb2 as analytics_v1_analytics_report_lifecycle_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_lifecycle_service_pb2_grpc as analytics_v1_analytics_report_lifecycle_service_pb2_grpc,
)
from acme.datahub.v1 import workspace_integration_service_pb2 as datahub_v1_workspace_integration_service_pb2
from acme.datahub.v1 import workspace_integration_service_pb2_grpc as datahub_v1_workspace_integration_service_pb2_grpc
from acme.performers.v1 import performer_query_service_pb2 as performers_v1_performer_query_service_pb2
from acme.performers.v1 import performer_query_service_pb2_grpc as performers_v1_performer_query_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2 as recommendations_v1_recommendation_model_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2_grpc as recommendations_v1_recommendation_model_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HandOffWorkspaceEventsStatusRecord:
    """What hand_off_workspace_events_status keeps of each ReplayWorkspaceEvents response."""

    status: str
    subject: str


class HandOffWorkspaceEventsStatusDestination(Protocol):
    """Where hand_off_workspace_events_status hands each record."""

    async def push(self, record: HandOffWorkspaceEventsStatusRecord) -> None: ...


class HandOffWorkspaceEventsStatusPerformerQuery:
    """Passes records to acme.performers.v1.PerformerQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = performers_v1_performer_query_service_pb2_grpc.PerformerQueryServiceStub(channel)

    async def push(self, record: HandOffWorkspaceEventsStatusRecord) -> None:
        await self.stub.SummarizePerformers(
            performers_v1_performer_query_service_pb2.SummarizePerformersRequest(
                reason=record.subject,
                performer_id=record.status,
            ),
            timeout=15,
        )


class HandOffWorkspaceEventsStatusAnalyticsReportLifecycle:
    """Sends records to acme.analytics.v1.AnalyticsReportLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_lifecycle_service_pb2_grpc.AnalyticsReportLifecycleServiceStub(
            channel,
        )

    @retry_transient
    async def push(self, record: HandOffWorkspaceEventsStatusRecord) -> None:
        await self.stub.ExpireAnalyticsReport(
            analytics_v1_analytics_report_lifecycle_service_pb2.ExpireAnalyticsReportRequest(
                analytics_report_id=record.subject,
                details=analytics_v1_analytics_report_lifecycle_service_pb2.ExpireAnalyticsReportRequest.Details(
                    reason_code=record.status,
                ),
            ),
            timeout=15,
        )


class HandOffWorkspaceEventsStatusRecommendationModelCalculation:
    """Passes records to acme.recommendations.v1.RecommendationModelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_calculation_service_pb2_grpc.RecommendationModelCalculationServiceStub(
            channel,
        )

    async def push(self, record: HandOffWorkspaceEventsStatusRecord) -> None:
        await self.stub.EstimateRecommendationModel(
            recommendations_v1_recommendation_model_calculation_service_pb2.EstimateRecommendationModelRequest(
                details=recommendations_v1_recommendation_model_calculation_service_pb2.EstimateRecommendationModelRequest.Details(
                    currency_code=record.subject,
                ),
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(
                    recommendation_model_id=record.status,
                ),
            ),
            timeout=15,
        )


class HandOffWorkspaceEventsStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: HandOffWorkspaceEventsStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def hand_off_workspace_events_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.WorkspaceIntegrationService/ReplayWorkspaceEvents and hands what it keeps to the sink
    of its kind.
    """
    origin = datahub_v1_workspace_integration_service_pb2_grpc.WorkspaceIntegrationServiceStub(channel)
    reply = await origin.ReplayWorkspaceEvents(
        datahub_v1_workspace_integration_service_pb2.ReplayWorkspaceEventsRequest(reason="live-hand-off-workspace-events-status"),
        timeout=15,
    )
    item = HandOffWorkspaceEventsStatusRecord(
        status=reply.result.status,
        subject=normalize(reply.workspace.subject),
    )
    await deliver_hand_off_workspace_events_status(channel, "performer-query", item)


async def deliver_hand_off_workspace_events_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffWorkspaceEventsStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: HandOffWorkspaceEventsStatusDestination = HandOffWorkspaceEventsStatusLogOnly()
    if kind == "performer-query":
        sink = HandOffWorkspaceEventsStatusPerformerQuery(channel)
    elif kind == "analytics-report-lifecycle":
        sink = HandOffWorkspaceEventsStatusAnalyticsReportLifecycle(channel)
    elif kind == "recommendation-model-calculation":
        sink = HandOffWorkspaceEventsStatusRecommendationModelCalculation(channel)
    await sink.push(record)
