"""Route lineage edge approval kind: reads acme.lineage.v1.LineageEdgeApprovalService/DelegateLineageEdgeApproval
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.forecasting.v1 import scenario_calculation_service_pb2 as forecasting_v1_scenario_calculation_service_pb2
from acme.forecasting.v1 import (
    scenario_calculation_service_pb2_grpc as forecasting_v1_scenario_calculation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc
from acme.notifications.v1 import notification_service_pb2 as notifications_v1_notification_service_pb2
from acme.notifications.v1 import notification_service_pb2_grpc as notifications_v1_notification_service_pb2_grpc
from acme.notifications.v1 import notifications_pb2 as notifications_v1_notifications_pb2
from acme.pipelines.v1 import pipeline_step_sync_service_pb2 as pipelines_v1_pipeline_step_sync_service_pb2
from acme.pipelines.v1 import pipeline_step_sync_service_pb2_grpc as pipelines_v1_pipeline_step_sync_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RouteLineageEdgeApprovalKindRecord:
    """What route_lineage_edge_approval_kind keeps of each DelegateLineageEdgeApproval response."""

    kind: str
    status: str
    lineage_edge_id: str


class RouteLineageEdgeApprovalKindTarget(Protocol):
    """Where route_lineage_edge_approval_kind hands each record."""

    async def push(self, record: RouteLineageEdgeApprovalKindRecord) -> None: ...


class RouteLineageEdgeApprovalKindPipelineStepSync:
    """Writes records to acme.pipelines.v1.PipelineStepSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_sync_service_pb2_grpc.PipelineStepSyncServiceStub(channel)

    async def push(self, record: RouteLineageEdgeApprovalKindRecord) -> None:
        await self.stub.SyncPipelineSteps(
            pipelines_v1_pipeline_step_sync_service_pb2.SyncPipelineStepsRequest(
                pipeline_step_id=record.status,
                details=pipelines_v1_pipeline_step_sync_service_pb2.SyncPipelineStepsRequest.Details(
                    cursor=record.lineage_edge_id,
                    peer_region=record.kind,
                ),
            ),
            timeout=5,
        )


class RouteLineageEdgeApprovalKindScenarioCalculation:
    """Sends records to acme.forecasting.v1.ScenarioCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_scenario_calculation_service_pb2_grpc.ScenarioCalculationServiceStub(channel)

    @retry_transient
    async def push(self, record: RouteLineageEdgeApprovalKindRecord) -> None:
        await self.stub.CalculateScenario(
            forecasting_v1_scenario_calculation_service_pb2.CalculateScenarioRequest(
                details=forecasting_v1_scenario_calculation_service_pb2.CalculateScenarioRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=5,
        )


class RouteLineageEdgeApprovalKindNotification:
    """Passes records to acme.notifications.v1.NotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_service_pb2_grpc.NotificationServiceStub(channel)

    async def push(self, record: RouteLineageEdgeApprovalKindRecord) -> None:
        await self.stub.CloneNotification(
            notifications_v1_notification_service_pb2.CloneNotificationRequest(
                request_id=record.status,
                notification=notifications_v1_notifications_pb2.Notification(notification_id=record.lineage_edge_id),
            ),
            timeout=5,
        )


async def route_lineage_edge_approval_kind(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeApprovalService/DelegateLineageEdgeApproval and hands what it keeps to the
    sink of its kind.
    """
    reader = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)
    reply = await reader.DelegateLineageEdgeApproval(
        lineage_v1_lineage_edge_approval_service_pb2.DelegateLineageEdgeApprovalRequest(reason="current-route-lineage-edge-approval-kind"),
        timeout=5,
    )
    item = RouteLineageEdgeApprovalKindRecord(
        kind=reply.lineage_edge.kind,
        status=reply.outcome.status,
        lineage_edge_id=normalize(reply.lineage_edge.lineage_edge_id),
    )
    sinks: dict[str, RouteLineageEdgeApprovalKindTarget] = {
        "pipeline-step-sync": RouteLineageEdgeApprovalKindPipelineStepSync(channel),
        "scenario-calculation": RouteLineageEdgeApprovalKindScenarioCalculation(channel),
        "notification": RouteLineageEdgeApprovalKindNotification(channel),
    }
    sink = sinks.get(os.environ.get("ROUTE_LINEAGE_EDGE_APPROVAL_KIND_TARGET", ""))
    if sink is None:
        return
    await sink.push(item)
