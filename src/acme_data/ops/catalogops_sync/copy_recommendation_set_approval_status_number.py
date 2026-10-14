"""Copy recommendation set approval status number: reads
acme.recommendations.v1.RecommendationSetApprovalService/GetRecommendationSetApprovalStatus and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.labeling.v1 import annotation_workflow_service_pb2 as labeling_v1_annotation_workflow_service_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2_grpc as labeling_v1_annotation_workflow_service_pb2_grpc
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc
from acme.pipelines.v1 import pipeline_workflow_service_pb2 as pipelines_v1_pipeline_workflow_service_pb2
from acme.pipelines.v1 import pipeline_workflow_service_pb2_grpc as pipelines_v1_pipeline_workflow_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2
from acme.recommendations.v1 import (
    recommendation_set_approval_service_pb2 as recommendations_v1_recommendation_set_approval_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_approval_service_pb2_grpc as recommendations_v1_recommendation_set_approval_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyRecommendationSetApprovalStatusNumberRecord:
    """What copy_recommendation_set_approval_status_number keeps of each GetRecommendationSetApprovalStatus response."""

    number: str
    recommendation_set_id: str


class CopyRecommendationSetApprovalStatusNumberWriter(Protocol):
    """Where copy_recommendation_set_approval_status_number hands each record."""

    async def apply(self, record: CopyRecommendationSetApprovalStatusNumberRecord) -> None: ...


class CopyRecommendationSetApprovalStatusNumberPipelineWorkflow:
    """Passes records to acme.pipelines.v1.PipelineWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_workflow_service_pb2_grpc.PipelineWorkflowServiceStub(channel)

    async def apply(self, record: CopyRecommendationSetApprovalStatusNumberRecord) -> None:
        await self.stub.CancelPipelineWorkflow(
            pipelines_v1_pipeline_workflow_service_pb2.CancelPipelineWorkflowRequest(
                reason=record.recommendation_set_id,
                pipeline=pipelines_v1_pipelines_pb2.Pipeline(pipeline_id=record.number),
            ),
            timeout=30,
        )


class CopyRecommendationSetApprovalStatusNumberAnnotationWorkflow:
    """Sends records to acme.labeling.v1.AnnotationWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_workflow_service_pb2_grpc.AnnotationWorkflowServiceStub(channel)

    @retry_transient
    async def apply(self, record: CopyRecommendationSetApprovalStatusNumberRecord) -> None:
        await self.stub.InspectAnnotationWorkflow(
            labeling_v1_annotation_workflow_service_pb2.InspectAnnotationWorkflowRequest(
                annotation_id=record.recommendation_set_id,
            ),
            timeout=30,
        )


class CopyRecommendationSetApprovalStatusNumberMetricSeriesAdmin:
    """Hands records to acme.metrics.v1.MetricSeriesAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)

    async def apply(self, record: CopyRecommendationSetApprovalStatusNumberRecord) -> None:
        await self.stub.ReassignMetricSeries(
            metrics_v1_metric_series_admin_service_pb2.ReassignMetricSeriesRequest(
                details=metrics_v1_metric_series_admin_service_pb2.ReassignMetricSeriesRequest.Details(
                    assignee_email=record.recommendation_set_id,
                ),
            ),
            timeout=30,
        )


async def copy_recommendation_set_approval_status_number(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.RecommendationSetApprovalService/GetRecommendationSetApprovalStatus and hands
    what it keeps to the sink of its kind.
    """
    source = recommendations_v1_recommendation_set_approval_service_pb2_grpc.RecommendationSetApprovalServiceStub(
        channel,
    )
    reply = await source.GetRecommendationSetApprovalStatus(
        recommendations_v1_recommendation_set_approval_service_pb2.GetRecommendationSetApprovalStatusRequest(recommendation_set_id="live-copy-recommendation-set-approval-status-number"),
        timeout=30,
    )
    item = CopyRecommendationSetApprovalStatusNumberRecord(
        number=reply.recommendation_set.number,
        recommendation_set_id=reply.recommendation_set.recommendation_set_id,
    )
    sinks: dict[str, CopyRecommendationSetApprovalStatusNumberWriter] = {
        "pipeline-workflow": CopyRecommendationSetApprovalStatusNumberPipelineWorkflow(channel),
        "annotation-workflow": CopyRecommendationSetApprovalStatusNumberAnnotationWorkflow(channel),
        "metric-series-admin": CopyRecommendationSetApprovalStatusNumberMetricSeriesAdmin(channel),
    }
    for kind, sink in sinks.items():
        if kind != "annotation-workflow":
            continue
        await sink.apply(item)
