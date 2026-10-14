"""Carry notification eligibility message: reads
acme.notifications.v1.NotificationValidationService/CheckNotificationEligibility and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.labeling.v1 import label_set_approval_service_pb2 as labeling_v1_label_set_approval_service_pb2
from acme.labeling.v1 import label_set_approval_service_pb2_grpc as labeling_v1_label_set_approval_service_pb2_grpc
from acme.labeling.v1 import label_set_lifecycle_service_pb2 as labeling_v1_label_set_lifecycle_service_pb2
from acme.labeling.v1 import label_set_lifecycle_service_pb2_grpc as labeling_v1_label_set_lifecycle_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.lineage.v1 import lineage_node_validation_service_pb2 as lineage_v1_lineage_node_validation_service_pb2
from acme.lineage.v1 import (
    lineage_node_validation_service_pb2_grpc as lineage_v1_lineage_node_validation_service_pb2_grpc,
)
from acme.notifications.v1 import (
    notification_validation_service_pb2 as notifications_v1_notification_validation_service_pb2,
)
from acme.notifications.v1 import (
    notification_validation_service_pb2_grpc as notifications_v1_notification_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_validation_service_pb2 as recommendations_v1_interaction_validation_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_validation_service_pb2_grpc as recommendations_v1_interaction_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CarryNotificationEligibilityMessageRecord:
    """What carry_notification_eligibility_message keeps of each CheckNotificationEligibility response."""

    message: str
    status: str
    subject: str
    result_message: str


class CarryNotificationEligibilityMessageWriter(Protocol):
    """Where carry_notification_eligibility_message hands each record."""

    async def write(self, record: CarryNotificationEligibilityMessageRecord) -> None: ...


class CarryNotificationEligibilityMessageInteractionValidation:
    """Passes records to acme.recommendations.v1.InteractionValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_validation_service_pb2_grpc.InteractionValidationServiceStub(channel)

    async def write(self, record: CarryNotificationEligibilityMessageRecord) -> None:
        await self.stub.NormalizeInteraction(
            recommendations_v1_interaction_validation_service_pb2.NormalizeInteractionRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(kind=record.result_message),
                reason=record.status,
            ),
            timeout=30,
        )


class CarryNotificationEligibilityMessageLabelSetApproval:
    """Passes records to acme.labeling.v1.LabelSetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_approval_service_pb2_grpc.LabelSetApprovalServiceStub(channel)

    async def write(self, record: CarryNotificationEligibilityMessageRecord) -> None:
        await self.stub.DelegateLabelSetApproval(
            labeling_v1_label_set_approval_service_pb2.DelegateLabelSetApprovalRequest(
                label_set=labeling_v1_labeling_pb2.LabelSet(parent_id=record.result_message),
                reason=record.message,
            ),
            timeout=30,
        )


class CarryNotificationEligibilityMessageLabelSetLifecycle:
    """Hands records to acme.labeling.v1.LabelSetLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_lifecycle_service_pb2_grpc.LabelSetLifecycleServiceStub(channel)

    async def write(self, record: CarryNotificationEligibilityMessageRecord) -> None:
        await self.stub.ScheduleLabelSetExpiry(
            labeling_v1_label_set_lifecycle_service_pb2.ScheduleLabelSetExpiryRequest(
                label_set_id=record.subject,
                label_set=labeling_v1_labeling_pb2.LabelSet(name=record.status),
                details=labeling_v1_label_set_lifecycle_service_pb2.ScheduleLabelSetExpiryRequest.Details(
                    initiated_by=record.result_message,
                ),
            ),
            timeout=30,
        )


class CarryNotificationEligibilityMessageLineageNodeValidation:
    """Passes records to acme.lineage.v1.LineageNodeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_validation_service_pb2_grpc.LineageNodeValidationServiceStub(channel)

    async def write(self, record: CarryNotificationEligibilityMessageRecord) -> None:
        await self.stub.PreviewLineageNode(
            lineage_v1_lineage_node_validation_service_pb2.PreviewLineageNodeRequest(
                details=lineage_v1_lineage_node_validation_service_pb2.PreviewLineageNodeRequest.Details(
                    locale=record.message,
                ),
            ),
            timeout=30,
        )


async def carry_notification_eligibility_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.notifications.v1.NotificationValidationService/CheckNotificationEligibility and hands what it
    keeps to the sink of its kind.
    """
    reader = notifications_v1_notification_validation_service_pb2_grpc.NotificationValidationServiceStub(channel)
    response = await reader.CheckNotificationEligibility(
        notifications_v1_notification_validation_service_pb2.CheckNotificationEligibilityRequest(notification_id="live-carry-notification-eligibility-message"),
        timeout=30,
    )
    record = CarryNotificationEligibilityMessageRecord(
        message=normalize(response.outcome.message),
        status=response.outcome.status,
        subject=response.notification.subject,
        result_message=normalize(response.result.message),
    )
    sinks: dict[str, CarryNotificationEligibilityMessageWriter] = {
        "interaction-validation": CarryNotificationEligibilityMessageInteractionValidation(channel),
        "label-set-approval": CarryNotificationEligibilityMessageLabelSetApproval(channel),
        "label-set-lifecycle": CarryNotificationEligibilityMessageLabelSetLifecycle(channel),
        "lineage-node-validation": CarryNotificationEligibilityMessageLineageNodeValidation(channel),
    }
    sink = sinks.get(os.environ.get("CARRY_NOTIFICATION_ELIGIBILITY_MESSAGE_TARGET", ""))
    if sink is None:
        return
    await sink.write(record)
