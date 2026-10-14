"""Relay pending lineage nodes token: reads acme.lineage.v1.LineageNodeApprovalService/ListPendingLineageNodes and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.compliance.v1 import compliance_case_query_service_pb2 as compliance_v1_compliance_case_query_service_pb2
from acme.compliance.v1 import (
    compliance_case_query_service_pb2_grpc as compliance_v1_compliance_case_query_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_approval_service_pb2 as lineage_v1_lineage_node_approval_service_pb2
from acme.lineage.v1 import lineage_node_approval_service_pb2_grpc as lineage_v1_lineage_node_approval_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2 as modelregistry_v1_registered_model_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2_grpc as modelregistry_v1_registered_model_lifecycle_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_approval_service_pb2 as pipelines_v1_pipeline_approval_service_pb2
from acme.pipelines.v1 import pipeline_approval_service_pb2_grpc as pipelines_v1_pipeline_approval_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RelayPendingLineageNodesTokenRecord:
    """What relay_pending_lineage_nodes_token keeps of each ListPendingLineageNodes response."""

    next_page_token: str
    message: str
    status: str


class RelayPendingLineageNodesTokenWriter(Protocol):
    """Where relay_pending_lineage_nodes_token hands each record."""

    async def send(self, record: RelayPendingLineageNodesTokenRecord) -> None: ...


class RelayPendingLineageNodesTokenPipelineApproval:
    """Writes records to acme.pipelines.v1.PipelineApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_approval_service_pb2_grpc.PipelineApprovalServiceStub(channel)

    async def send(self, record: RelayPendingLineageNodesTokenRecord) -> None:
        await self.stub.SubmitPipeline(
            pipelines_v1_pipeline_approval_service_pb2.SubmitPipelineRequest(
                reason=record.next_page_token,
            ),
            timeout=10,
        )


class RelayPendingLineageNodesTokenRegisteredModelLifecycle:
    """Sends records to acme.modelregistry.v1.RegisteredModelLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_lifecycle_service_pb2_grpc.RegisteredModelLifecycleServiceStub(
            channel,
        )

    async def send(self, record: RelayPendingLineageNodesTokenRecord) -> None:
        await self.stub.TerminateRegisteredModel(
            modelregistry_v1_registered_model_lifecycle_service_pb2.TerminateRegisteredModelRequest(
                registered_model_id=record.message,
            ),
            timeout=10,
        )


class RelayPendingLineageNodesTokenComplianceCaseQuery:
    """Sends records to acme.compliance.v1.ComplianceCaseQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = compliance_v1_compliance_case_query_service_pb2_grpc.ComplianceCaseQueryServiceStub(channel)

    async def send(self, record: RelayPendingLineageNodesTokenRecord) -> None:
        await self.stub.PeekComplianceCase(
            compliance_v1_compliance_case_query_service_pb2.PeekComplianceCaseRequest(
                compliance_case_id=record.message,
            ),
            timeout=10,
        )


class RelayPendingLineageNodesTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: RelayPendingLineageNodesTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def relay_pending_lineage_nodes_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageNodeApprovalService/ListPendingLineageNodes and hands what it keeps to the sink
    of its kind.
    """
    source = lineage_v1_lineage_node_approval_service_pb2_grpc.LineageNodeApprovalServiceStub(channel)
    got = await source.ListPendingLineageNodes(
        lineage_v1_lineage_node_approval_service_pb2.ListPendingLineageNodesRequest(order_by="default-relay-pending-lineage-nodes-token"),
        timeout=10,
    )
    record = RelayPendingLineageNodesTokenRecord(
        next_page_token=normalize(got.page_info.next_page_token),
        message=normalize(got.result.message),
        status=got.result.status,
    )
    await dispatch_relay_pending_lineage_nodes_token(channel, "pipeline-approval", record)


async def dispatch_relay_pending_lineage_nodes_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: RelayPendingLineageNodesTokenRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = RelayPendingLineageNodesTokenLogOnly().send
    if kind == "pipeline-approval":
        write = RelayPendingLineageNodesTokenPipelineApproval(channel).send
    elif kind == "registered-model-lifecycle":
        write = RelayPendingLineageNodesTokenRegisteredModelLifecycle(channel).send
    elif kind == "compliance-case-query":
        write = RelayPendingLineageNodesTokenComplianceCaseQuery(channel).send
    await write(record)
