"""Export pipeline run id: reads acme.pipelines.v1.PipelineRunLifecycleService/ActivatePipelineRun and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import workspace_query_service_pb2 as datahub_v1_workspace_query_service_pb2
from acme.datahub.v1 import workspace_query_service_pb2_grpc as datahub_v1_workspace_query_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_lifecycle_service_pb2 as pipelines_v1_pipeline_run_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportPipelineRunIdRecord:
    """What export_pipeline_run_id keeps of each ActivatePipelineRun response."""

    reference_id: str
    pipeline_run_id: str


class ExportPipelineRunIdSink(Protocol):
    """Where export_pipeline_run_id hands each record."""

    async def deliver(self, record: ExportPipelineRunIdRecord) -> None: ...


class ExportPipelineRunIdWorkspaceQuery:
    """Writes records to acme.datahub.v1.WorkspaceQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_query_service_pb2_grpc.WorkspaceQueryServiceStub(channel)

    async def deliver(self, record: ExportPipelineRunIdRecord) -> None:
        await self.stub.FindWorkspaces(
            datahub_v1_workspace_query_service_pb2.FindWorkspacesRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.reference_id),
            ),
            timeout=30,
        )


class ExportPipelineRunIdLineageEdgeApproval:
    """Hands records to acme.lineage.v1.LineageEdgeApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)

    async def deliver(self, record: ExportPipelineRunIdRecord) -> None:
        await self.stub.EscalateLineageEdge(
            lineage_v1_lineage_edge_approval_service_pb2.EscalateLineageEdgeRequest(
                lineage_edge_id=record.pipeline_run_id,
            ),
            timeout=30,
        )


async def export_pipeline_run_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunLifecycleService/ActivatePipelineRun and hands what it keeps to the sink
    of its kind.
    """
    origin = pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc.PipelineRunLifecycleServiceStub(channel)
    reply = await origin.ActivatePipelineRun(
        pipelines_v1_pipeline_run_lifecycle_service_pb2.ActivatePipelineRunRequest(reason="primary-export-pipeline-run-id"),
        timeout=30,
    )
    row = ExportPipelineRunIdRecord(
        reference_id=normalize(reply.outcome.reference_id),
        pipeline_run_id=normalize(reply.pipeline_run.pipeline_run_id),
    )
    sinks: dict[str, ExportPipelineRunIdSink] = {
        "workspace-query": ExportPipelineRunIdWorkspaceQuery(channel),
        "lineage-edge-approval": ExportPipelineRunIdLineageEdgeApproval(channel),
    }
    await route_export_pipeline_run_id(row, "workspace-query", sinks)


async def route_export_pipeline_run_id(
    record: ExportPipelineRunIdRecord,
    kind: str,
    sinks: dict[str,
    ExportPipelineRunIdSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].deliver(record)
