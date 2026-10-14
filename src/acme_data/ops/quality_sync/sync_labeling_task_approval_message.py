"""Sync labeling task approval message: reads
acme.labeling.v1.LabelingTaskApprovalService/CommentLabelingTaskApproval and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2 as analytics_v1_funnel_calculation_service_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2_grpc as analytics_v1_funnel_calculation_service_pb2_grpc
from acme.datahub.v1 import workspace_reporting_service_pb2 as datahub_v1_workspace_reporting_service_pb2
from acme.datahub.v1 import workspace_reporting_service_pb2_grpc as datahub_v1_workspace_reporting_service_pb2_grpc
from acme.labeling.v1 import labeling_task_approval_service_pb2 as labeling_v1_labeling_task_approval_service_pb2
from acme.labeling.v1 import (
    labeling_task_approval_service_pb2_grpc as labeling_v1_labeling_task_approval_service_pb2_grpc,
)
from acme.orders.v1 import order_calculation_service_pb2 as orders_v1_order_calculation_service_pb2
from acme.orders.v1 import order_calculation_service_pb2_grpc as orders_v1_order_calculation_service_pb2_grpc
from acme.orders.v1 import orders_pb2 as orders_v1_orders_pb2

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncLabelingTaskApprovalMessageRecord:
    """What sync_labeling_task_approval_message keeps of each CommentLabelingTaskApproval response."""

    message: str
    correlation_id: str
    reference_id: str


class SyncLabelingTaskApprovalMessageTarget(Protocol):
    """Where sync_labeling_task_approval_message hands each record."""

    async def send(self, record: SyncLabelingTaskApprovalMessageRecord) -> None: ...


class SyncLabelingTaskApprovalMessageFunnelCalculation:
    """Passes records to acme.analytics.v1.FunnelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_calculation_service_pb2_grpc.FunnelCalculationServiceStub(channel)

    async def send(self, record: SyncLabelingTaskApprovalMessageRecord) -> None:
        await self.stub.CompareFunnelOptions(
            analytics_v1_funnel_calculation_service_pb2.CompareFunnelOptionsRequest(
                funnel=analytics_v1_analytics_pb2.Funnel(funnel_id=record.correlation_id, description=record.message),
            ),
            timeout=30,
        )


class SyncLabelingTaskApprovalMessageOrderCalculation:
    """Sends records to acme.orders.v1.OrderCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = orders_v1_order_calculation_service_pb2_grpc.OrderCalculationServiceStub(channel)

    async def send(self, record: SyncLabelingTaskApprovalMessageRecord) -> None:
        await self.stub.QuoteOrder(
            orders_v1_order_calculation_service_pb2.QuoteOrderRequest(
                order=orders_v1_orders_pb2.Order(number=record.reference_id),
            ),
            timeout=30,
        )


class SyncLabelingTaskApprovalMessageWorkspaceReporting:
    """Writes records to acme.datahub.v1.WorkspaceReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_reporting_service_pb2_grpc.WorkspaceReportingServiceStub(channel)

    async def send(self, record: SyncLabelingTaskApprovalMessageRecord) -> None:
        await self.stub.DeleteWorkspaceReport(
            datahub_v1_workspace_reporting_service_pb2.DeleteWorkspaceReportRequest(
                workspace_id=record.message,
                reason=record.reference_id,
            ),
            timeout=30,
        )


class SyncLabelingTaskApprovalMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: SyncLabelingTaskApprovalMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def sync_labeling_task_approval_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelingTaskApprovalService/CommentLabelingTaskApproval and hands what it keeps to the
    sink of its kind.
    """
    origin = labeling_v1_labeling_task_approval_service_pb2_grpc.LabelingTaskApprovalServiceStub(channel)
    reply = await origin.CommentLabelingTaskApproval(
        labeling_v1_labeling_task_approval_service_pb2.CommentLabelingTaskApprovalRequest(labeling_task_id="default-sync-labeling-task-approval-message"),
        timeout=30,
    )
    item = SyncLabelingTaskApprovalMessageRecord(
        message=normalize(reply.result.message),
        correlation_id=reply.result.correlation_id,
        reference_id=reply.outcome.reference_id,
    )
    await deliver_sync_labeling_task_approval_message(channel, "funnel-calculation", item)


async def deliver_sync_labeling_task_approval_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncLabelingTaskApprovalMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: SyncLabelingTaskApprovalMessageTarget
    match kind:
        case "funnel-calculation":
            sink = SyncLabelingTaskApprovalMessageFunnelCalculation(channel)
        case "order-calculation":
            sink = SyncLabelingTaskApprovalMessageOrderCalculation(channel)
        case "workspace-reporting":
            sink = SyncLabelingTaskApprovalMessageWorkspaceReporting(channel)
        case _:
            sink = SyncLabelingTaskApprovalMessageLogOnly()
    await sink.send(record)
