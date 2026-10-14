"""Export dashboard export id: reads acme.metrics.v1.DashboardExportService/GetDashboardExport and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2 as labeling_v1_labeling_task_query_service_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2_grpc as labeling_v1_labeling_task_query_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_validation_service_pb2 as lineage_v1_lineage_edge_validation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_validation_service_pb2_grpc as lineage_v1_lineage_edge_validation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.metrics.v1 import dashboard_export_service_pb2 as metrics_v1_dashboard_export_service_pb2
from acme.metrics.v1 import dashboard_export_service_pb2_grpc as metrics_v1_dashboard_export_service_pb2_grpc
from acme.pipelines.v1 import pipeline_service_pb2 as pipelines_v1_pipeline_service_pb2
from acme.pipelines.v1 import pipeline_service_pb2_grpc as pipelines_v1_pipeline_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2 as recommendations_v1_recommendation_model_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2_grpc as recommendations_v1_recommendation_model_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportDashboardExportIdRecord:
    """What export_dashboard_export_id keeps of each GetDashboardExport response."""

    dashboard_id: str
    notes: str
    status: str


class ExportDashboardExportIdDestination(Protocol):
    """Where export_dashboard_export_id hands each record."""

    async def forward(self, record: ExportDashboardExportIdRecord) -> None: ...


class ExportDashboardExportIdPipeline:
    """Sends records to acme.pipelines.v1.PipelineService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_service_pb2_grpc.PipelineServiceStub(channel)

    async def forward(self, record: ExportDashboardExportIdRecord) -> None:
        await self.stub.CreatePipeline(
            pipelines_v1_pipeline_service_pb2.CreatePipelineRequest(
                request_id=record.dashboard_id,
                pipeline=pipelines_v1_pipelines_pb2.Pipeline(title=record.notes),
            ),
            timeout=30,
        )


class ExportDashboardExportIdLabelingTaskQuery:
    """Hands records to acme.labeling.v1.LabelingTaskQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_query_service_pb2_grpc.LabelingTaskQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportDashboardExportIdRecord) -> None:
        await self.stub.SuggestLabelingTasks(
            labeling_v1_labeling_task_query_service_pb2.SuggestLabelingTasksRequest(
                filter=labeling_v1_labeling_task_query_service_pb2.SuggestLabelingTasksRequest.Filter(
                    region=record.notes,
                    query=record.dashboard_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
            ),
            timeout=30,
        )


class ExportDashboardExportIdLineageEdgeValidation:
    """Sends records to acme.lineage.v1.LineageEdgeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_validation_service_pb2_grpc.LineageEdgeValidationServiceStub(channel)

    async def forward(self, record: ExportDashboardExportIdRecord) -> None:
        await self.stub.NormalizeLineageEdge(
            lineage_v1_lineage_edge_validation_service_pb2.NormalizeLineageEdgeRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(lineage_edge_id=record.dashboard_id),
                reason=record.status,
                details=lineage_v1_lineage_edge_validation_service_pb2.NormalizeLineageEdgeRequest.Details(
                    locale=record.notes,
                ),
            ),
            timeout=30,
        )


class ExportDashboardExportIdRecommendationModelCalculation:
    """Passes records to acme.recommendations.v1.RecommendationModelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_calculation_service_pb2_grpc.RecommendationModelCalculationServiceStub(
            channel,
        )

    async def forward(self, record: ExportDashboardExportIdRecord) -> None:
        await self.stub.CalculateRecommendationModel(
            recommendations_v1_recommendation_model_calculation_service_pb2.CalculateRecommendationModelRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(
                    code=record.status,
                    recommendation_model_id=record.dashboard_id,
                ),
            ),
            timeout=30,
        )


async def export_dashboard_export_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.DashboardExportService/GetDashboardExport and hands what it keeps to the sink of its
    kind.
    """
    source = metrics_v1_dashboard_export_service_pb2_grpc.DashboardExportServiceStub(channel)
    reply = await source.GetDashboardExport(
        metrics_v1_dashboard_export_service_pb2.GetDashboardExportRequest(dashboard_id="live-export-dashboard-export-id"),
        timeout=30,
    )
    record = ExportDashboardExportIdRecord(
        dashboard_id=reply.dashboard.dashboard_id,
        notes=reply.dashboard.notes,
        status=normalize(reply.result.status),
    )
    sinks: dict[str, ExportDashboardExportIdDestination] = {
        "pipeline": ExportDashboardExportIdPipeline(channel),
        "labeling-task-query": ExportDashboardExportIdLabelingTaskQuery(channel),
        "lineage-edge-validation": ExportDashboardExportIdLineageEdgeValidation(channel),
        "recommendation-model-calculation": ExportDashboardExportIdRecommendationModelCalculation(channel),
    }
    await route_export_dashboard_export_id(record, "labeling-task-query", sinks)


async def route_export_dashboard_export_id(
    record: ExportDashboardExportIdRecord,
    kind: str,
    sinks: dict[str,
    ExportDashboardExportIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].forward(record)
