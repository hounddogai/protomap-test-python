"""Sync interaction workflow id: reads acme.recommendations.v1.InteractionWorkflowService/ResumeInteractionWorkflow
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import (
    anomaly_feedback_calculation_service_pb2 as anomalies_v1_anomaly_feedback_calculation_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_calculation_service_pb2_grpc as anomalies_v1_anomaly_feedback_calculation_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2 as dispatch_v1_dispatch_order_service_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2_grpc as dispatch_v1_dispatch_order_service_pb2_grpc
from acme.lineage.v1 import impact_calculation_service_pb2 as lineage_v1_impact_calculation_service_pb2
from acme.lineage.v1 import impact_calculation_service_pb2_grpc as lineage_v1_impact_calculation_service_pb2_grpc
from acme.recommendations.v1 import (
    interaction_workflow_service_pb2 as recommendations_v1_interaction_workflow_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_workflow_service_pb2_grpc as recommendations_v1_interaction_workflow_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncInteractionWorkflowIdRecord:
    """What sync_interaction_workflow_id keeps of each ResumeInteractionWorkflow response."""

    correlation_id: str
    source: str
    reference_id: str
    message: str


class SyncInteractionWorkflowIdWriter(Protocol):
    """Where sync_interaction_workflow_id hands each record."""

    async def forward(self, record: SyncInteractionWorkflowIdRecord) -> None: ...


class SyncInteractionWorkflowIdDispatchOrder:
    """Writes records to acme.dispatch.v1.DispatchOrderService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_service_pb2_grpc.DispatchOrderServiceStub(channel)

    @retry_transient
    async def forward(self, record: SyncInteractionWorkflowIdRecord) -> None:
        await self.stub.SearchDispatchOrders(
            dispatch_v1_dispatch_order_service_pb2.SearchDispatchOrdersRequest(
                filter=dispatch_v1_dispatch_order_service_pb2.SearchDispatchOrdersRequest.Filter(
                    query=record.message,
                    owner_id=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.source),
            ),
            timeout=5,
        )


class SyncInteractionWorkflowIdAnomalyFeedbackCalculation:
    """Writes records to acme.anomalies.v1.AnomalyFeedbackCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_calculation_service_pb2_grpc.AnomalyFeedbackCalculationServiceStub(
            channel,
        )

    async def forward(self, record: SyncInteractionWorkflowIdRecord) -> None:
        await self.stub.RecalculateAnomalyFeedbacks(
            anomalies_v1_anomaly_feedback_calculation_service_pb2.RecalculateAnomalyFeedbacksRequest(
                details=anomalies_v1_anomaly_feedback_calculation_service_pb2.RecalculateAnomalyFeedbacksRequest.Details(
                    currency_code=record.correlation_id,
                ),
                anomaly_feedback=anomalies_v1_anomalies_pb2.AnomalyFeedback(anomaly_feedback_id=record.message),
            ),
            timeout=5,
        )


class SyncInteractionWorkflowIdImpactCalculation:
    """Writes records to acme.lineage.v1.ImpactCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_calculation_service_pb2_grpc.ImpactCalculationServiceStub(channel)

    async def forward(self, record: SyncInteractionWorkflowIdRecord) -> None:
        await self.stub.SimulateImpact(
            lineage_v1_impact_calculation_service_pb2.SimulateImpactRequest(
                details=lineage_v1_impact_calculation_service_pb2.SimulateImpactRequest.Details(
                    currency_code=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class SyncInteractionWorkflowIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: SyncInteractionWorkflowIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def sync_interaction_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.InteractionWorkflowService/ResumeInteractionWorkflow and hands what it keeps to
    the sink of its kind.
    """
    reader = recommendations_v1_interaction_workflow_service_pb2_grpc.InteractionWorkflowServiceStub(channel)
    response = await reader.ResumeInteractionWorkflow(
        recommendations_v1_interaction_workflow_service_pb2.ResumeInteractionWorkflowRequest(interaction_id="default-sync-interaction-workflow-id"),
        timeout=5,
    )
    record = SyncInteractionWorkflowIdRecord(
        correlation_id=response.interaction.correlation_id,
        source=normalize(response.interaction.source),
        reference_id=response.outcome.reference_id,
        message=normalize(response.outcome.message),
    )
    await deliver_sync_interaction_workflow_id(channel, "anomaly-feedback-calculation", record)


async def deliver_sync_interaction_workflow_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncInteractionWorkflowIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: SyncInteractionWorkflowIdWriter = SyncInteractionWorkflowIdLogOnly()
    if kind == "dispatch-order":
        sink = SyncInteractionWorkflowIdDispatchOrder(channel)
    elif kind == "anomaly-feedback-calculation":
        sink = SyncInteractionWorkflowIdAnomalyFeedbackCalculation(channel)
    elif kind == "impact-calculation":
        sink = SyncInteractionWorkflowIdImpactCalculation(channel)
    await sink.forward(record)
