"""Mirror lineage edges timezone: reads acme.lineage.v1.LineageEdgeQueryService/SummarizeLineageEdges and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import detector_workflow_service_pb2 as anomalies_v1_detector_workflow_service_pb2
from acme.anomalies.v1 import detector_workflow_service_pb2_grpc as anomalies_v1_detector_workflow_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_query_service_pb2 as lineage_v1_lineage_edge_query_service_pb2
from acme.lineage.v1 import lineage_edge_query_service_pb2_grpc as lineage_v1_lineage_edge_query_service_pb2_grpc
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2 as modelregistry_v1_registered_model_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2_grpc as modelregistry_v1_registered_model_approval_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorLineageEdgesTimezoneRecord:
    """What mirror_lineage_edges_timezone keeps of each SummarizeLineageEdges response."""

    timezone: str
    status: str
    report_id: str


class MirrorLineageEdgesTimezoneTarget(Protocol):
    """Where mirror_lineage_edges_timezone hands each record."""

    async def apply(self, record: MirrorLineageEdgesTimezoneRecord) -> None: ...


class MirrorLineageEdgesTimezoneDetectorWorkflow:
    """Hands records to acme.anomalies.v1.DetectorWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_workflow_service_pb2_grpc.DetectorWorkflowServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorLineageEdgesTimezoneRecord) -> None:
        await self.stub.StartDetectorWorkflow(
            anomalies_v1_detector_workflow_service_pb2.StartDetectorWorkflowRequest(
                reason=record.timezone,
                detector=anomalies_v1_anomalies_pb2.Detector(name=record.status),
            ),
            timeout=30,
        )


class MirrorLineageEdgesTimezoneRegisteredModelApproval:
    """Passes records to acme.modelregistry.v1.RegisteredModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_approval_service_pb2_grpc.RegisteredModelApprovalServiceStub(
            channel,
        )

    async def apply(self, record: MirrorLineageEdgesTimezoneRecord) -> None:
        await self.stub.RejectRegisteredModel(
            modelregistry_v1_registered_model_approval_service_pb2.RejectRegisteredModelRequest(
                registered_model_id=record.report_id,
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(registered_model_id=record.status),
            ),
            timeout=30,
        )


async def mirror_lineage_edges_timezone(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeQueryService/SummarizeLineageEdges and hands what it keeps to the sink of
    its kind.
    """
    reader = lineage_v1_lineage_edge_query_service_pb2_grpc.LineageEdgeQueryServiceStub(channel)
    got = await reader.SummarizeLineageEdges(
        lineage_v1_lineage_edge_query_service_pb2.SummarizeLineageEdgesRequest(reason="main-mirror-lineage-edges-timezone"),
        timeout=30,
    )
    record = MirrorLineageEdgesTimezoneRecord(
        timezone=normalize(got.period.timezone),
        status=got.result.status,
        report_id=normalize(got.report_id),
    )
    sinks: dict[str, MirrorLineageEdgesTimezoneTarget] = {
        "detector-workflow": MirrorLineageEdgesTimezoneDetectorWorkflow(channel),
        "registered-model-approval": MirrorLineageEdgesTimezoneRegisteredModelApproval(channel),
    }
    await route_mirror_lineage_edges_timezone(record, "registered-model-approval", sinks)


async def route_mirror_lineage_edges_timezone(
    record: MirrorLineageEdgesTimezoneRecord,
    kind: str,
    sinks: dict[str,
    MirrorLineageEdgesTimezoneTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.apply(record)
