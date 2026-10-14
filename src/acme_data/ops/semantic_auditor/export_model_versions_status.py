"""Export model versions status: reads acme.modelregistry.v1.ModelVersionQueryService/BrowseModelVersions and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import (
    customer_segment_approval_service_pb2 as customers_v1_customer_segment_approval_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2_grpc as customers_v1_customer_segment_approval_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.modelregistry.v1 import model_version_query_service_pb2 as modelregistry_v1_model_version_query_service_pb2
from acme.modelregistry.v1 import (
    model_version_query_service_pb2_grpc as modelregistry_v1_model_version_query_service_pb2_grpc,
)
from acme.telehealth.v1 import telehealth_pb2 as telehealth_v1_telehealth_pb2
from acme.telehealth.v1 import video_visit_service_pb2 as telehealth_v1_video_visit_service_pb2
from acme.telehealth.v1 import video_visit_service_pb2_grpc as telehealth_v1_video_visit_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportModelVersionsStatusRecord:
    """What export_model_versions_status keeps of each BrowseModelVersions response."""

    status: str
    correlation_id: str
    next_page_token: str


class ExportModelVersionsStatusDestination(Protocol):
    """Where export_model_versions_status hands each record."""

    async def apply(self, record: ExportModelVersionsStatusRecord) -> None: ...


class ExportModelVersionsStatusLineageEdgeApproval:
    """Writes records to acme.lineage.v1.LineageEdgeApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)

    @retry_transient
    async def apply(self, record: ExportModelVersionsStatusRecord) -> None:
        await self.stub.EscalateLineageEdge(
            lineage_v1_lineage_edge_approval_service_pb2.EscalateLineageEdgeRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(correlation_id=record.correlation_id),
            ),
            timeout=5,
        )


class ExportModelVersionsStatusVideoVisit:
    """Writes records to acme.telehealth.v1.VideoVisitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_service_pb2_grpc.VideoVisitServiceStub(channel)

    async def apply(self, record: ExportModelVersionsStatusRecord) -> None:
        await self.stub.CreateVideoVisit(
            telehealth_v1_video_visit_service_pb2.CreateVideoVisitRequest(
                video_visit=telehealth_v1_telehealth_pb2.VideoVisit(
                    video_visit_id=record.status,
                    title=record.next_page_token,
                ),
                request_id=record.correlation_id,
            ),
            timeout=5,
        )


class ExportModelVersionsStatusCustomerSegmentApproval:
    """Passes records to acme.customers.v1.CustomerSegmentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_approval_service_pb2_grpc.CustomerSegmentApprovalServiceStub(channel)

    async def apply(self, record: ExportModelVersionsStatusRecord) -> None:
        await self.stub.EscalateCustomerSegment(
            customers_v1_customer_segment_approval_service_pb2.EscalateCustomerSegmentRequest(
                customer_segment=customers_v1_customers_pb2.CustomerSegment(
                    description=record.correlation_id,
                    name=record.status,
                ),
            ),
            timeout=5,
        )


async def export_model_versions_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionQueryService/BrowseModelVersions and hands what it keeps to the sink
    of its kind.
    """
    upstream = modelregistry_v1_model_version_query_service_pb2_grpc.ModelVersionQueryServiceStub(channel)
    reply = await upstream.BrowseModelVersions(
        modelregistry_v1_model_version_query_service_pb2.BrowseModelVersionsRequest(order_by="main-export-model-versions-status"),
        timeout=5,
    )
    record = ExportModelVersionsStatusRecord(
        status=normalize(reply.result.status),
        correlation_id=reply.result.correlation_id,
        next_page_token=reply.page_info.next_page_token,
    )
    for sink in (
        ExportModelVersionsStatusLineageEdgeApproval(channel),
        ExportModelVersionsStatusVideoVisit(channel),
        ExportModelVersionsStatusCustomerSegmentApproval(channel),
    ):
        await sink.apply(record)
