"""Hand off feature view workflow id: reads acme.featurestore.v1.FeatureViewWorkflowService/RetryFeatureViewWorkflow
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import funnel_approval_service_pb2 as analytics_v1_funnel_approval_service_pb2
from acme.analytics.v1 import funnel_approval_service_pb2_grpc as analytics_v1_funnel_approval_service_pb2_grpc
from acme.customers.v1 import customer_calculation_service_pb2 as customers_v1_customer_calculation_service_pb2
from acme.customers.v1 import (
    customer_calculation_service_pb2_grpc as customers_v1_customer_calculation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.featurestore.v1 import feature_view_workflow_service_pb2 as featurestore_v1_feature_view_workflow_service_pb2
from acme.featurestore.v1 import (
    feature_view_workflow_service_pb2_grpc as featurestore_v1_feature_view_workflow_service_pb2_grpc,
)
from acme.notifications.v1 import notification_service_pb2 as notifications_v1_notification_service_pb2
from acme.notifications.v1 import notification_service_pb2_grpc as notifications_v1_notification_service_pb2_grpc


@dataclass(frozen=True)
class HandOffFeatureViewWorkflowIdRecord:
    """What hand_off_feature_view_workflow_id keeps of each RetryFeatureViewWorkflow response."""

    reference_id: str
    name: str
    code: str
    status: str


class HandOffFeatureViewWorkflowIdTarget(Protocol):
    """Where hand_off_feature_view_workflow_id hands each record."""

    async def deliver(self, record: HandOffFeatureViewWorkflowIdRecord) -> None: ...


class HandOffFeatureViewWorkflowIdFunnelApproval:
    """Passes records to acme.analytics.v1.FunnelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_approval_service_pb2_grpc.FunnelApprovalServiceStub(channel)

    async def deliver(self, record: HandOffFeatureViewWorkflowIdRecord) -> None:
        await self.stub.DelegateFunnelApproval(
            analytics_v1_funnel_approval_service_pb2.DelegateFunnelApprovalRequest(
                funnel=analytics_v1_analytics_pb2.Funnel(description=record.name),
            ),
            timeout=15,
        )


class HandOffFeatureViewWorkflowIdNotification:
    """Hands records to acme.notifications.v1.NotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_service_pb2_grpc.NotificationServiceStub(channel)

    async def deliver(self, record: HandOffFeatureViewWorkflowIdRecord) -> None:
        await self.stub.CloneNotification(
            notifications_v1_notification_service_pb2.CloneNotificationRequest(
                request_id=record.status,
            ),
            timeout=15,
        )


class HandOffFeatureViewWorkflowIdCustomerCalculation:
    """Hands records to acme.customers.v1.CustomerCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_calculation_service_pb2_grpc.CustomerCalculationServiceStub(channel)

    async def deliver(self, record: HandOffFeatureViewWorkflowIdRecord) -> None:
        await self.stub.EstimateCustomer(
            customers_v1_customer_calculation_service_pb2.EstimateCustomerRequest(
                reason=record.status,
                customer=customers_v1_customers_pb2.Customer(customer_id=record.code),
                customer_id=record.reference_id,
            ),
            timeout=15,
        )


async def hand_off_feature_view_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewWorkflowService/RetryFeatureViewWorkflow and hands what it keeps to the
    sink of its kind.
    """
    reader = featurestore_v1_feature_view_workflow_service_pb2_grpc.FeatureViewWorkflowServiceStub(channel)
    reply = await reader.RetryFeatureViewWorkflow(
        featurestore_v1_feature_view_workflow_service_pb2.RetryFeatureViewWorkflowRequest(reason="current-hand-off-feature-view-workflow-id"),
        timeout=15,
    )
    record = HandOffFeatureViewWorkflowIdRecord(
        reference_id=reply.outcome.reference_id,
        name=reply.feature_view.name,
        code=reply.feature_view.code,
        status=reply.outcome.status,
    )
    await act_on_hand_off_feature_view_workflow_id(channel, "notification", record)


async def act_on_hand_off_feature_view_workflow_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffFeatureViewWorkflowIdRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "funnel-approval": lambda: HandOffFeatureViewWorkflowIdFunnelApproval(channel).deliver(record),
        "notification": lambda: HandOffFeatureViewWorkflowIdNotification(channel).deliver(record),
        "customer-calculation": lambda: HandOffFeatureViewWorkflowIdCustomerCalculation(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
