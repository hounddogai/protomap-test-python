"""Push recommendation set workflow message: reads
acme.recommendations.v1.RecommendationSetWorkflowService/CancelRecommendationSetWorkflow and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.lineage.v1 import lineage_node_sync_service_pb2 as lineage_v1_lineage_node_sync_service_pb2
from acme.lineage.v1 import lineage_node_sync_service_pb2_grpc as lineage_v1_lineage_node_sync_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.maintenance.v1 import work_order_calculation_service_pb2 as maintenance_v1_work_order_calculation_service_pb2
from acme.maintenance.v1 import (
    work_order_calculation_service_pb2_grpc as maintenance_v1_work_order_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2 as recommendations_v1_recommendation_set_workflow_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2_grpc as recommendations_v1_recommendation_set_workflow_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushRecommendationSetWorkflowMessageRecord:
    """What push_recommendation_set_workflow_message keeps of each CancelRecommendationSetWorkflow response."""

    message: str
    recommendation_set_id: str
    number: str
    correlation_id: str


class PushRecommendationSetWorkflowMessageSink(Protocol):
    """Where push_recommendation_set_workflow_message hands each record."""

    async def write(self, record: PushRecommendationSetWorkflowMessageRecord) -> None: ...


class PushRecommendationSetWorkflowMessageWorkOrderCalculation:
    """Writes records to acme.maintenance.v1.WorkOrderCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = maintenance_v1_work_order_calculation_service_pb2_grpc.WorkOrderCalculationServiceStub(channel)

    async def write(self, record: PushRecommendationSetWorkflowMessageRecord) -> None:
        await self.stub.ExplainWorkOrderCalculation(
            maintenance_v1_work_order_calculation_service_pb2.ExplainWorkOrderCalculationRequest(
                reason=record.recommendation_set_id,
                work_order_id=record.correlation_id,
            ),
            timeout=30,
        )


class PushRecommendationSetWorkflowMessageLineageNodeSync:
    """Writes records to acme.lineage.v1.LineageNodeSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_sync_service_pb2_grpc.LineageNodeSyncServiceStub(channel)

    @retry_transient
    async def write(self, record: PushRecommendationSetWorkflowMessageRecord) -> None:
        await self.stub.PushLineageNode(
            lineage_v1_lineage_node_sync_service_pb2.PushLineageNodeRequest(
                lineage_node=lineage_v1_lineage_pb2.LineageNode(name=record.correlation_id),
            ),
            timeout=30,
        )


async def push_recommendation_set_workflow_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.RecommendationSetWorkflowService/CancelRecommendationSetWorkflow and hands what
    it keeps to the sink of its kind.
    """
    reader = recommendations_v1_recommendation_set_workflow_service_pb2_grpc.RecommendationSetWorkflowServiceStub(
        channel,
    )
    found = await reader.CancelRecommendationSetWorkflow(
        recommendations_v1_recommendation_set_workflow_service_pb2.CancelRecommendationSetWorkflowRequest(reason="default-push-recommendation-set-workflow-message"),
        timeout=30,
    )
    row = PushRecommendationSetWorkflowMessageRecord(
        message=found.outcome.message,
        recommendation_set_id=found.recommendation_set.recommendation_set_id,
        number=found.recommendation_set.number,
        correlation_id=found.result.correlation_id,
    )
    sinks: list[PushRecommendationSetWorkflowMessageSink] = [
        PushRecommendationSetWorkflowMessageWorkOrderCalculation(channel),
        PushRecommendationSetWorkflowMessageLineageNodeSync(channel),
    ]
    await sinks[0].write(row)
