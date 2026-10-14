"""Settle annotation workflows status: reads acme.labeling.v1.AnnotationWorkflowService/ListAnnotationWorkflows and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_workflow_service_pb2 as analytics_v1_analytics_event_workflow_service_pb2
from acme.analytics.v1 import (
    analytics_event_workflow_service_pb2_grpc as analytics_v1_analytics_event_workflow_service_pb2_grpc,
)
from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2 as forecasting_v1_forecast_model_approval_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2_grpc as forecasting_v1_forecast_model_approval_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2 as labeling_v1_annotation_workflow_service_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2_grpc as labeling_v1_annotation_workflow_service_pb2_grpc
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2 as modelregistry_v1_deployment_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2_grpc as modelregistry_v1_deployment_calculation_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2


@dataclass(frozen=True)
class SettleAnnotationWorkflowsStatusRecord:
    """What settle_annotation_workflows_status keeps of each ListAnnotationWorkflows response."""

    status: str
    correlation_id: str
    message: str
    next_page_token: str


class SettleAnnotationWorkflowsStatusWriter(Protocol):
    """Where settle_annotation_workflows_status hands each record."""

    async def send(self, record: SettleAnnotationWorkflowsStatusRecord) -> None: ...


class SettleAnnotationWorkflowsStatusAnalyticsEventWorkflow:
    """Hands records to acme.analytics.v1.AnalyticsEventWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_event_workflow_service_pb2_grpc.AnalyticsEventWorkflowServiceStub(channel)

    async def send(self, record: SettleAnnotationWorkflowsStatusRecord) -> None:
        await self.stub.RetryAnalyticsEventWorkflow(
            analytics_v1_analytics_event_workflow_service_pb2.RetryAnalyticsEventWorkflowRequest(
                details=analytics_v1_analytics_event_workflow_service_pb2.RetryAnalyticsEventWorkflowRequest.Details(
                    initiated_by=record.next_page_token,
                ),
                analytics_event=analytics_v1_analytics_pb2.AnalyticsEvent(correlation_id=record.message),
            ),
            timeout=5,
        )


class SettleAnnotationWorkflowsStatusDeploymentCalculation:
    """Hands records to acme.modelregistry.v1.DeploymentCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_calculation_service_pb2_grpc.DeploymentCalculationServiceStub(channel)

    async def send(self, record: SettleAnnotationWorkflowsStatusRecord) -> None:
        await self.stub.EstimateDeployment(
            modelregistry_v1_deployment_calculation_service_pb2.EstimateDeploymentRequest(
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(
                    title=record.message,
                    deployment_id=record.correlation_id,
                ),
                deployment_id=record.status,
            ),
            timeout=5,
        )


class SettleAnnotationWorkflowsStatusForecastModelApproval:
    """Hands records to acme.forecasting.v1.ForecastModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_approval_service_pb2_grpc.ForecastModelApprovalServiceStub(channel)

    async def send(self, record: SettleAnnotationWorkflowsStatusRecord) -> None:
        await self.stub.CommentForecastModelApproval(
            forecasting_v1_forecast_model_approval_service_pb2.CommentForecastModelApprovalRequest(
                forecast_model=forecasting_v1_forecasting_pb2.ForecastModel(name=record.correlation_id),
                details=forecasting_v1_forecast_model_approval_service_pb2.CommentForecastModelApprovalRequest.Details(
                    approver_email=record.message,
                ),
            ),
            timeout=5,
        )


async def settle_annotation_workflows_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationWorkflowService/ListAnnotationWorkflows and hands what it keeps to the sink
    of its kind.
    """
    reader = labeling_v1_annotation_workflow_service_pb2_grpc.AnnotationWorkflowServiceStub(channel)
    reply = await reader.ListAnnotationWorkflows(
        labeling_v1_annotation_workflow_service_pb2.ListAnnotationWorkflowsRequest(order_by="default-settle-annotation-workflows-status"),
        timeout=5,
    )
    row = SettleAnnotationWorkflowsStatusRecord(
        status=reply.result.status,
        correlation_id=reply.result.correlation_id,
        message=reply.result.message,
        next_page_token=reply.page_info.next_page_token,
    )
    sinks: dict[str, SettleAnnotationWorkflowsStatusWriter] = {
        "analytics-event-workflow": SettleAnnotationWorkflowsStatusAnalyticsEventWorkflow(channel),
        "deployment-calculation": SettleAnnotationWorkflowsStatusDeploymentCalculation(channel),
        "forecast-model-approval": SettleAnnotationWorkflowsStatusForecastModelApproval(channel),
    }
    await route_settle_annotation_workflows_status(row, "deployment-calculation", sinks)


async def route_settle_annotation_workflows_status(
    record: SettleAnnotationWorkflowsStatusRecord,
    kind: str,
    sinks: dict[str,
    SettleAnnotationWorkflowsStatusWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.send(record)
