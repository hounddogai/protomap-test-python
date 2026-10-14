"""Export recommendation set workflows token: reads
acme.recommendations.v1.RecommendationSetWorkflowService/ListRecommendationSetWorkflows and hands what it keeps to
acme.featurestore.v1.FeatureViewLifecycleService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2 as featurestore_v1_feature_view_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2_grpc as featurestore_v1_feature_view_lifecycle_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2 as recommendations_v1_recommendation_set_workflow_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2_grpc as recommendations_v1_recommendation_set_workflow_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportRecommendationSetWorkflowsTokenRecord:
    """What export_recommendation_set_workflows_token keeps of each ListRecommendationSetWorkflows response."""

    next_page_token: str
    status: str
    correlation_id: str


class ExportRecommendationSetWorkflowsTokenFeatureViewLifecycle:
    """Sends records to acme.featurestore.v1.FeatureViewLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_lifecycle_service_pb2_grpc.FeatureViewLifecycleServiceStub(channel)

    @retry_transient
    async def send(self, record: ExportRecommendationSetWorkflowsTokenRecord) -> None:
        await self.stub.ReinstateFeatureView(
            featurestore_v1_feature_view_lifecycle_service_pb2.ReinstateFeatureViewRequest(
                reason=record.status,
                details=featurestore_v1_feature_view_lifecycle_service_pb2.ReinstateFeatureViewRequest.Details(
                    reason_code=record.next_page_token,
                ),
            ),
            timeout=15,
        )


async def export_recommendation_set_workflows_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.RecommendationSetWorkflowService/ListRecommendationSetWorkflows and hands what
    it keeps to acme.featurestore.v1.FeatureViewLifecycleService.
    """
    reader = recommendations_v1_recommendation_set_workflow_service_pb2_grpc.RecommendationSetWorkflowServiceStub(
        channel,
    )
    got = await reader.ListRecommendationSetWorkflows(
        recommendations_v1_recommendation_set_workflow_service_pb2.ListRecommendationSetWorkflowsRequest(order_by="live-export-recommendation-set-workflows-token"),
        timeout=15,
    )
    record = ExportRecommendationSetWorkflowsTokenRecord(
        next_page_token=got.page_info.next_page_token,
        status=got.result.status,
        correlation_id=got.result.correlation_id,
    )
    await ExportRecommendationSetWorkflowsTokenFeatureViewLifecycle(channel).send(record)
