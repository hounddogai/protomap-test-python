"""Route feature value workflows status: reads
acme.featurestore.v1.FeatureValueWorkflowService/ListFeatureValueWorkflows and hands what it keeps to
acme.analytics.v1.AnalyticsReportLifecycleService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.analytics.v1 import (
    analytics_report_lifecycle_service_pb2 as analytics_v1_analytics_report_lifecycle_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_lifecycle_service_pb2_grpc as analytics_v1_analytics_report_lifecycle_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2 as featurestore_v1_feature_value_workflow_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2_grpc as featurestore_v1_feature_value_workflow_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RouteFeatureValueWorkflowsStatusRecord:
    """What route_feature_value_workflows_status keeps of each ListFeatureValueWorkflows response."""

    status: str
    next_page_token: str
    correlation_id: str
    message: str


class RouteFeatureValueWorkflowsStatusAnalyticsReportLifecycle:
    """Writes records to acme.analytics.v1.AnalyticsReportLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_lifecycle_service_pb2_grpc.AnalyticsReportLifecycleServiceStub(
            channel,
        )

    async def deliver(self, record: RouteFeatureValueWorkflowsStatusRecord) -> None:
        await self.stub.ExpireAnalyticsReport(
            analytics_v1_analytics_report_lifecycle_service_pb2.ExpireAnalyticsReportRequest(
                analytics_report_id=record.message,
                reason=record.status,
            ),
            timeout=30,
        )


async def route_feature_value_workflows_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueWorkflowService/ListFeatureValueWorkflows and hands what it keeps to
    acme.analytics.v1.AnalyticsReportLifecycleService.
    """
    reader = featurestore_v1_feature_value_workflow_service_pb2_grpc.FeatureValueWorkflowServiceStub(channel)
    got = await reader.ListFeatureValueWorkflows(
        featurestore_v1_feature_value_workflow_service_pb2.ListFeatureValueWorkflowsRequest(order_by="main-route-feature-value-workflows-status"),
        timeout=30,
    )
    entry = RouteFeatureValueWorkflowsStatusRecord(
        status=normalize(got.result.status),
        next_page_token=normalize(got.page_info.next_page_token),
        correlation_id=got.result.correlation_id,
        message=normalize(got.result.message),
    )
    await RouteFeatureValueWorkflowsStatusAnalyticsReportLifecycle(channel).deliver(entry)
