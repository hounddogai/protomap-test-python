"""Mirror get route bindings token: reads acme.edgegateway.v1.RouteBindingService/BatchGetRouteBindings and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.edgegateway.v1 import route_binding_service_pb2 as edgegateway_v1_route_binding_service_pb2
from acme.edgegateway.v1 import route_binding_service_pb2_grpc as edgegateway_v1_route_binding_service_pb2_grpc
from acme.featurestore.v1 import entity_approval_service_pb2 as featurestore_v1_entity_approval_service_pb2
from acme.featurestore.v1 import entity_approval_service_pb2_grpc as featurestore_v1_entity_approval_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_reporting_service_pb2 as lineage_v1_lineage_edge_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_edge_reporting_service_pb2_grpc as lineage_v1_lineage_edge_reporting_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_validation_service_pb2 as recommendations_v1_interaction_validation_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_validation_service_pb2_grpc as recommendations_v1_interaction_validation_service_pb2_grpc,
)


@dataclass(frozen=True)
class MirrorGetRouteBindingsTokenRecord:
    """What mirror_get_route_bindings_token keeps of each BatchGetRouteBindings response."""

    next_page_token: str
    status: str


class MirrorGetRouteBindingsTokenTarget(Protocol):
    """Where mirror_get_route_bindings_token hands each record."""

    async def forward(self, record: MirrorGetRouteBindingsTokenRecord) -> None: ...


class MirrorGetRouteBindingsTokenEntityApproval:
    """Hands records to acme.featurestore.v1.EntityApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_approval_service_pb2_grpc.EntityApprovalServiceStub(channel)

    async def forward(self, record: MirrorGetRouteBindingsTokenRecord) -> None:
        await self.stub.CommentEntityApproval(
            featurestore_v1_entity_approval_service_pb2.CommentEntityApprovalRequest(
                details=featurestore_v1_entity_approval_service_pb2.CommentEntityApprovalRequest.Details(
                    comment=record.next_page_token,
                ),
            ),
            timeout=15,
        )


class MirrorGetRouteBindingsTokenLineageEdgeReporting:
    """Writes records to acme.lineage.v1.LineageEdgeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_reporting_service_pb2_grpc.LineageEdgeReportingServiceStub(channel)

    async def forward(self, record: MirrorGetRouteBindingsTokenRecord) -> None:
        await self.stub.CountLineageEdgeTotals(
            lineage_v1_lineage_edge_reporting_service_pb2.CountLineageEdgeTotalsRequest(
                filter=lineage_v1_lineage_edge_reporting_service_pb2.CountLineageEdgeTotalsRequest.Filter(
                    query=record.status,
                ),
            ),
            timeout=15,
        )


class MirrorGetRouteBindingsTokenInteractionValidation:
    """Writes records to acme.recommendations.v1.InteractionValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_validation_service_pb2_grpc.InteractionValidationServiceStub(channel)

    async def forward(self, record: MirrorGetRouteBindingsTokenRecord) -> None:
        await self.stub.ValidateInteraction(
            recommendations_v1_interaction_validation_service_pb2.ValidateInteractionRequest(
                interaction_id=record.next_page_token,
            ),
            timeout=15,
        )


async def mirror_get_route_bindings_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.edgegateway.v1.RouteBindingService/BatchGetRouteBindings and hands what it keeps to the sink of
    its kind.
    """
    origin = edgegateway_v1_route_binding_service_pb2_grpc.RouteBindingServiceStub(channel)
    found = await origin.BatchGetRouteBindings(
        edgegateway_v1_route_binding_service_pb2.BatchGetRouteBindingsRequest(),
        timeout=15,
    )
    item = MirrorGetRouteBindingsTokenRecord(
        next_page_token=found.page_info.next_page_token,
        status=found.result.status,
    )
    sinks: dict[str, MirrorGetRouteBindingsTokenTarget] = {
        "entity-approval": MirrorGetRouteBindingsTokenEntityApproval(channel),
        "lineage-edge-reporting": MirrorGetRouteBindingsTokenLineageEdgeReporting(channel),
        "interaction-validation": MirrorGetRouteBindingsTokenInteractionValidation(channel),
    }
    sink = sinks.get(os.environ.get("MIRROR_GET_ROUTE_BINDINGS_TOKEN_TARGET", ""))
    if sink is None:
        return
    await sink.forward(item)
