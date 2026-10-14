"""Replay broadcasts id: reads acme.broadcasts.v1.BroadcastService/SearchBroadcasts and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.broadcasts.v1 import broadcast_service_pb2 as broadcasts_v1_broadcast_service_pb2
from acme.broadcasts.v1 import broadcast_service_pb2_grpc as broadcasts_v1_broadcast_service_pb2_grpc
from acme.labeling.v1 import annotation_approval_service_pb2 as labeling_v1_annotation_approval_service_pb2
from acme.labeling.v1 import annotation_approval_service_pb2_grpc as labeling_v1_annotation_approval_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.lineage.v1 import lineage_edge_validation_service_pb2 as lineage_v1_lineage_edge_validation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_validation_service_pb2_grpc as lineage_v1_lineage_edge_validation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2 as modelregistry_v1_deployment_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2_grpc as modelregistry_v1_deployment_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayBroadcastsIdRecord:
    """What replay_broadcasts_id keeps of each SearchBroadcasts response."""

    correlation_id: str
    message: str
    status: str


class ReplayBroadcastsIdSink(Protocol):
    """Where replay_broadcasts_id hands each record."""

    async def push(self, record: ReplayBroadcastsIdRecord) -> None: ...


class ReplayBroadcastsIdAnnotationApproval:
    """Writes records to acme.labeling.v1.AnnotationApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_approval_service_pb2_grpc.AnnotationApprovalServiceStub(channel)

    async def push(self, record: ReplayBroadcastsIdRecord) -> None:
        await self.stub.EscalateAnnotation(
            labeling_v1_annotation_approval_service_pb2.EscalateAnnotationRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(
                    annotation_id=record.correlation_id,
                    source=record.message,
                ),
            ),
            timeout=15,
        )


class ReplayBroadcastsIdLineageEdgeValidation:
    """Writes records to acme.lineage.v1.LineageEdgeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_validation_service_pb2_grpc.LineageEdgeValidationServiceStub(channel)

    @retry_transient
    async def push(self, record: ReplayBroadcastsIdRecord) -> None:
        await self.stub.CheckLineageEdgeEligibility(
            lineage_v1_lineage_edge_validation_service_pb2.CheckLineageEdgeEligibilityRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(
                    source=record.message,
                    lineage_edge_id=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class ReplayBroadcastsIdDeploymentCalculation:
    """Passes records to acme.modelregistry.v1.DeploymentCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_calculation_service_pb2_grpc.DeploymentCalculationServiceStub(channel)

    async def push(self, record: ReplayBroadcastsIdRecord) -> None:
        await self.stub.CompareDeploymentOptions(
            modelregistry_v1_deployment_calculation_service_pb2.CompareDeploymentOptionsRequest(
                deployment_id=record.correlation_id,
                reason=record.message,
            ),
            timeout=15,
        )


async def replay_broadcasts_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.broadcasts.v1.BroadcastService/SearchBroadcasts and hands what it keeps to the sink of its kind."""
    source = broadcasts_v1_broadcast_service_pb2_grpc.BroadcastServiceStub(channel)
    got = await source.SearchBroadcasts(
        broadcasts_v1_broadcast_service_pb2.SearchBroadcastsRequest(order_by="live-replay-broadcasts-id"),
        timeout=15,
    )
    entry = ReplayBroadcastsIdRecord(
        correlation_id=got.result.correlation_id,
        message=normalize(got.result.message),
        status=got.result.status,
    )
    sinks: list[ReplayBroadcastsIdSink] = [
        ReplayBroadcastsIdAnnotationApproval(channel),
        ReplayBroadcastsIdLineageEdgeValidation(channel),
        ReplayBroadcastsIdDeploymentCalculation(channel),
    ]
    await sinks[2].push(entry)
