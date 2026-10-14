"""Forward notification id: reads acme.notifications.v1.NotificationService/CloneNotification and hands what it
keeps to acme.lineage.v1.LineageEdgeWorkflowService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.lineage.v1 import lineage_edge_workflow_service_pb2 as lineage_v1_lineage_edge_workflow_service_pb2
from acme.lineage.v1 import lineage_edge_workflow_service_pb2_grpc as lineage_v1_lineage_edge_workflow_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.notifications.v1 import notification_service_pb2 as notifications_v1_notification_service_pb2
from acme.notifications.v1 import notification_service_pb2_grpc as notifications_v1_notification_service_pb2_grpc


@dataclass(frozen=True)
class ForwardNotificationIdRecord:
    """What forward_notification_id keeps of each CloneNotification response."""

    notification_id: str
    status: str


class ForwardNotificationIdLineageEdgeWorkflow:
    """Passes records to acme.lineage.v1.LineageEdgeWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_workflow_service_pb2_grpc.LineageEdgeWorkflowServiceStub(channel)

    async def forward(self, record: ForwardNotificationIdRecord) -> None:
        await self.stub.ResumeLineageEdgeWorkflow(
            lineage_v1_lineage_edge_workflow_service_pb2.ResumeLineageEdgeWorkflowRequest(
                details=lineage_v1_lineage_edge_workflow_service_pb2.ResumeLineageEdgeWorkflowRequest.Details(
                    initiated_by=record.status,
                ),
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(correlation_id=record.notification_id),
            ),
            timeout=30,
        )


async def forward_notification_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.notifications.v1.NotificationService/CloneNotification and hands what it keeps to
    acme.lineage.v1.LineageEdgeWorkflowService.
    """
    reader = notifications_v1_notification_service_pb2_grpc.NotificationServiceStub(channel)
    found = await reader.CloneNotification(
        notifications_v1_notification_service_pb2.CloneNotificationRequest(request_id="nightly-forward-notification-id"),
        timeout=30,
    )
    entry = ForwardNotificationIdRecord(
        notification_id=found.notification.notification_id,
        status=found.result.status,
    )
    await ForwardNotificationIdLineageEdgeWorkflow(channel).forward(entry)
