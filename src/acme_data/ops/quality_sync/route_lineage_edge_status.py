"""Route lineage edge status: reads acme.lineage.v1.LineageEdgeApprovalService/RejectLineageEdge and hands what it
keeps to acme.featurestore.v1.FeatureViewService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.featurestore.v1 import feature_view_service_pb2 as featurestore_v1_feature_view_service_pb2
from acme.featurestore.v1 import feature_view_service_pb2_grpc as featurestore_v1_feature_view_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RouteLineageEdgeStatusRecord:
    """What route_lineage_edge_status keeps of each RejectLineageEdge response."""

    status: str
    reference_id: str
    correlation_id: str


class RouteLineageEdgeStatusFeatureView:
    """Hands records to acme.featurestore.v1.FeatureViewService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_service_pb2_grpc.FeatureViewServiceStub(channel)

    async def push(self, record: RouteLineageEdgeStatusRecord) -> None:
        await self.stub.ListFeatureViews(
            featurestore_v1_feature_view_service_pb2.ListFeatureViewsRequest(
                filter=featurestore_v1_feature_view_service_pb2.ListFeatureViewsRequest.Filter(region=record.status),
                order_by=record.correlation_id,
            ),
            timeout=30,
        )


async def route_lineage_edge_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeApprovalService/RejectLineageEdge and hands what it keeps to
    acme.featurestore.v1.FeatureViewService.
    """
    source = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)
    reply = await source.RejectLineageEdge(
        lineage_v1_lineage_edge_approval_service_pb2.RejectLineageEdgeRequest(reason="live-route-lineage-edge-status"),
        timeout=30,
    )
    record = RouteLineageEdgeStatusRecord(
        status=normalize(reply.result.status),
        reference_id=reply.outcome.reference_id,
        correlation_id=reply.lineage_edge.correlation_id,
    )
    await RouteLineageEdgeStatusFeatureView(channel).push(record)
