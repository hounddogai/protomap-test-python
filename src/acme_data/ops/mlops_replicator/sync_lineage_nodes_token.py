"""Sync lineage nodes token: reads acme.lineage.v1.LineageNodeQueryService/BrowseLineageNodes and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_calculation_service_pb2 as admissions_v1_admission_calculation_service_pb2
from acme.admissions.v1 import (
    admission_calculation_service_pb2_grpc as admissions_v1_admission_calculation_service_pb2_grpc,
)
from acme.admissions.v1 import admissions_pb2 as admissions_v1_admissions_pb2
from acme.lineage.v1 import lineage_node_query_service_pb2 as lineage_v1_lineage_node_query_service_pb2
from acme.lineage.v1 import lineage_node_query_service_pb2_grpc as lineage_v1_lineage_node_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncLineageNodesTokenRecord:
    """What sync_lineage_nodes_token keeps of each BrowseLineageNodes response."""

    next_page_token: str
    correlation_id: str


class SyncLineageNodesTokenWriter(Protocol):
    """Where sync_lineage_nodes_token hands each record."""

    async def apply(self, record: SyncLineageNodesTokenRecord) -> None: ...


class SyncLineageNodesTokenPipelineRunApproval:
    """Passes records to acme.pipelines.v1.PipelineRunApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)

    @retry_transient
    async def apply(self, record: SyncLineageNodesTokenRecord) -> None:
        await self.stub.EscalatePipelineRun(
            pipelines_v1_pipeline_run_approval_service_pb2.EscalatePipelineRunRequest(
                reason=record.next_page_token,
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(subject=record.correlation_id),
            ),
            timeout=30,
        )


class SyncLineageNodesTokenAdmissionCalculation:
    """Sends records to acme.admissions.v1.AdmissionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_calculation_service_pb2_grpc.AdmissionCalculationServiceStub(channel)

    async def apply(self, record: SyncLineageNodesTokenRecord) -> None:
        await self.stub.CalculateAdmission(
            admissions_v1_admission_calculation_service_pb2.CalculateAdmissionRequest(
                admission=admissions_v1_admissions_pb2.Admission(kind=record.next_page_token),
            ),
            timeout=30,
        )


async def sync_lineage_nodes_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageNodeQueryService/BrowseLineageNodes and hands what it keeps to the sink of its
    kind.
    """
    upstream = lineage_v1_lineage_node_query_service_pb2_grpc.LineageNodeQueryServiceStub(channel)
    found = await upstream.BrowseLineageNodes(
        lineage_v1_lineage_node_query_service_pb2.BrowseLineageNodesRequest(order_by="primary-sync-lineage-nodes-token"),
        timeout=30,
    )
    row = SyncLineageNodesTokenRecord(
        next_page_token=found.page_info.next_page_token,
        correlation_id=normalize(found.result.correlation_id),
    )
    sinks: dict[str, SyncLineageNodesTokenWriter] = {
        "pipeline-run-approval": SyncLineageNodesTokenPipelineRunApproval(channel),
        "admission-calculation": SyncLineageNodesTokenAdmissionCalculation(channel),
    }
    await route_sync_lineage_nodes_token(row, "pipeline-run-approval", sinks)


async def route_sync_lineage_nodes_token(
    record: SyncLineageNodesTokenRecord,
    kind: str,
    sinks: dict[str,
    SyncLineageNodesTokenWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.apply(record)
