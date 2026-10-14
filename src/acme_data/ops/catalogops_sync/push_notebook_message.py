"""Push notebook message: reads acme.datahub.v1.NotebookService/DeleteNotebook and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2 as analytics_v1_cohort_workflow_service_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2_grpc as analytics_v1_cohort_workflow_service_pb2_grpc
from acme.datahub.v1 import notebook_service_pb2 as datahub_v1_notebook_service_pb2
from acme.datahub.v1 import notebook_service_pb2_grpc as datahub_v1_notebook_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_import_service_pb2 as lineage_v1_lineage_edge_import_service_pb2
from acme.lineage.v1 import lineage_edge_import_service_pb2_grpc as lineage_v1_lineage_edge_import_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushNotebookMessageRecord:
    """What push_notebook_message keeps of each DeleteNotebook response."""

    message: str
    status: str
    correlation_id: str


class PushNotebookMessageTarget(Protocol):
    """Where push_notebook_message hands each record."""

    async def forward(self, record: PushNotebookMessageRecord) -> None: ...


class PushNotebookMessagePipelineRunApproval:
    """Hands records to acme.pipelines.v1.PipelineRunApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)

    async def forward(self, record: PushNotebookMessageRecord) -> None:
        await self.stub.RecallPipelineRun(
            pipelines_v1_pipeline_run_approval_service_pb2.RecallPipelineRunRequest(
                pipeline_run_id=record.status,
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(subject=record.correlation_id),
            ),
            timeout=5,
        )


class PushNotebookMessageCohortWorkflow:
    """Writes records to acme.analytics.v1.CohortWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_workflow_service_pb2_grpc.CohortWorkflowServiceStub(channel)

    async def forward(self, record: PushNotebookMessageRecord) -> None:
        await self.stub.AdvanceCohortWorkflow(
            analytics_v1_cohort_workflow_service_pb2.AdvanceCohortWorkflowRequest(
                cohort=analytics_v1_analytics_pb2.Cohort(cohort_id=record.status),
                details=analytics_v1_cohort_workflow_service_pb2.AdvanceCohortWorkflowRequest.Details(
                    step=record.message,
                ),
            ),
            timeout=5,
        )


class PushNotebookMessageLineageEdgeImport:
    """Writes records to acme.lineage.v1.LineageEdgeImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_import_service_pb2_grpc.LineageEdgeImportServiceStub(channel)

    @retry_transient
    async def forward(self, record: PushNotebookMessageRecord) -> None:
        await self.stub.MapLineageEdgeImportColumns(
            lineage_v1_lineage_edge_import_service_pb2.MapLineageEdgeImportColumnsRequest(
                reason=record.status,
                lineage_edge_id=record.message,
                details=lineage_v1_lineage_edge_import_service_pb2.MapLineageEdgeImportColumnsRequest.Details(
                    locale=record.correlation_id,
                ),
            ),
            timeout=5,
        )


async def push_notebook_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.NotebookService/DeleteNotebook and hands what it keeps to the sink of its kind."""
    reader = datahub_v1_notebook_service_pb2_grpc.NotebookServiceStub(channel)
    got = await reader.DeleteNotebook(
        datahub_v1_notebook_service_pb2.DeleteNotebookRequest(etag="main-push-notebook-message"),
        timeout=5,
    )
    record = PushNotebookMessageRecord(
        message=got.result.message,
        status=got.result.status,
        correlation_id=got.result.correlation_id,
    )
    sinks: dict[str, PushNotebookMessageTarget] = {
        "pipeline-run-approval": PushNotebookMessagePipelineRunApproval(channel),
        "cohort-workflow": PushNotebookMessageCohortWorkflow(channel),
        "lineage-edge-import": PushNotebookMessageLineageEdgeImport(channel),
    }
    await route_push_notebook_message(record, "cohort-workflow", sinks)


async def route_push_notebook_message(
    record: PushNotebookMessageRecord,
    kind: str,
    sinks: dict[str,
    PushNotebookMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
