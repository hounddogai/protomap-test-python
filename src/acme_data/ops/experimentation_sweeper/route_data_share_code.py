"""Route data share code: reads acme.datahub.v1.DataShareValidationService/ScoreDataShare and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import data_share_validation_service_pb2 as datahub_v1_data_share_validation_service_pb2
from acme.datahub.v1 import data_share_validation_service_pb2_grpc as datahub_v1_data_share_validation_service_pb2_grpc
from acme.lineage.v1 import impact_workflow_service_pb2 as lineage_v1_impact_workflow_service_pb2
from acme.lineage.v1 import impact_workflow_service_pb2_grpc as lineage_v1_impact_workflow_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_validation_service_pb2 as lineage_v1_lineage_edge_validation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_validation_service_pb2_grpc as lineage_v1_lineage_edge_validation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2


@dataclass(frozen=True)
class RouteDataShareCodeRecord:
    """What route_data_share_code keeps of each ScoreDataShare response."""

    currency_code: str
    status: str
    notes: str


class RouteDataShareCodeWriter(Protocol):
    """Where route_data_share_code hands each record."""

    async def forward(self, record: RouteDataShareCodeRecord) -> None: ...


class RouteDataShareCodeLineageEdgeValidation:
    """Hands records to acme.lineage.v1.LineageEdgeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_validation_service_pb2_grpc.LineageEdgeValidationServiceStub(channel)

    async def forward(self, record: RouteDataShareCodeRecord) -> None:
        await self.stub.NormalizeLineageEdge(
            lineage_v1_lineage_edge_validation_service_pb2.NormalizeLineageEdgeRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(kind=record.notes),
            ),
            timeout=5,
        )


class RouteDataShareCodeImpactWorkflow:
    """Sends records to acme.lineage.v1.ImpactWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_workflow_service_pb2_grpc.ImpactWorkflowServiceStub(channel)

    async def forward(self, record: RouteDataShareCodeRecord) -> None:
        await self.stub.AdvanceImpactWorkflow(
            lineage_v1_impact_workflow_service_pb2.AdvanceImpactWorkflowRequest(
                impact=lineage_v1_lineage_pb2.Impact(impact_id=record.status, subject=record.notes),
                impact_id=record.currency_code,
            ),
            timeout=5,
        )


async def route_data_share_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.DataShareValidationService/ScoreDataShare and hands what it keeps to the sink of its
    kind.
    """
    upstream = datahub_v1_data_share_validation_service_pb2_grpc.DataShareValidationServiceStub(channel)
    found = await upstream.ScoreDataShare(
        datahub_v1_data_share_validation_service_pb2.ScoreDataShareRequest(reason="default-route-data-share-code"),
        timeout=5,
    )
    entry = RouteDataShareCodeRecord(
        currency_code=found.breakdown.currency_code,
        status=found.result.status,
        notes=found.data_share.notes,
    )
    await act_on_route_data_share_code(channel, "impact-workflow", entry)


async def act_on_route_data_share_code(channel: grpc.aio.Channel, kind: str, record: RouteDataShareCodeRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "lineage-edge-validation": lambda: RouteDataShareCodeLineageEdgeValidation(channel).forward(record),
        "impact-workflow": lambda: RouteDataShareCodeImpactWorkflow(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
