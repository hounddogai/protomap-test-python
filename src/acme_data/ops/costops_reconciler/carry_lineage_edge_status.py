"""Carry lineage edge status: reads acme.lineage.v1.LineageEdgeLifecycleService/SuspendLineageEdge and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2 as featurestore_v1_feature_value_workflow_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2_grpc as featurestore_v1_feature_value_workflow_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_calculation_service_pb2 as labeling_v1_label_set_calculation_service_pb2
from acme.labeling.v1 import (
    label_set_calculation_service_pb2_grpc as labeling_v1_label_set_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.lineage.v1 import lineage_edge_lifecycle_service_pb2 as lineage_v1_lineage_edge_lifecycle_service_pb2
from acme.lineage.v1 import (
    lineage_edge_lifecycle_service_pb2_grpc as lineage_v1_lineage_edge_lifecycle_service_pb2_grpc,
)
from acme.maintenance.v1 import work_order_query_service_pb2 as maintenance_v1_work_order_query_service_pb2
from acme.maintenance.v1 import work_order_query_service_pb2_grpc as maintenance_v1_work_order_query_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryLineageEdgeStatusRecord:
    """What carry_lineage_edge_status keeps of each SuspendLineageEdge response."""

    status: str
    correlation_id: str


class CarryLineageEdgeStatusSink(Protocol):
    """Where carry_lineage_edge_status hands each record."""

    async def forward(self, record: CarryLineageEdgeStatusRecord) -> None: ...


class CarryLineageEdgeStatusWorkOrderQuery:
    """Hands records to acme.maintenance.v1.WorkOrderQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = maintenance_v1_work_order_query_service_pb2_grpc.WorkOrderQueryServiceStub(channel)

    async def forward(self, record: CarryLineageEdgeStatusRecord) -> None:
        await self.stub.LookupWorkOrder(
            maintenance_v1_work_order_query_service_pb2.LookupWorkOrderRequest(
                work_order_id=record.correlation_id,
            ),
            timeout=5,
        )


class CarryLineageEdgeStatusFeatureValueWorkflow:
    """Sends records to acme.featurestore.v1.FeatureValueWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_workflow_service_pb2_grpc.FeatureValueWorkflowServiceStub(channel)

    async def forward(self, record: CarryLineageEdgeStatusRecord) -> None:
        await self.stub.SignalFeatureValueWorkflow(
            featurestore_v1_feature_value_workflow_service_pb2.SignalFeatureValueWorkflowRequest(
                reason=record.status,
                details=featurestore_v1_feature_value_workflow_service_pb2.SignalFeatureValueWorkflowRequest.Details(
                    initiated_by=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class CarryLineageEdgeStatusLabelSetCalculation:
    """Passes records to acme.labeling.v1.LabelSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_calculation_service_pb2_grpc.LabelSetCalculationServiceStub(channel)

    async def forward(self, record: CarryLineageEdgeStatusRecord) -> None:
        await self.stub.CalculateLabelSet(
            labeling_v1_label_set_calculation_service_pb2.CalculateLabelSetRequest(
                label_set=labeling_v1_labeling_pb2.LabelSet(parent_id=record.status),
            ),
            timeout=5,
        )


class CarryLineageEdgeStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: CarryLineageEdgeStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def carry_lineage_edge_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeLifecycleService/SuspendLineageEdge and hands what it keeps to the sink of
    its kind.
    """
    source = lineage_v1_lineage_edge_lifecycle_service_pb2_grpc.LineageEdgeLifecycleServiceStub(channel)
    reply = await source.SuspendLineageEdge(
        lineage_v1_lineage_edge_lifecycle_service_pb2.SuspendLineageEdgeRequest(reason="primary-carry-lineage-edge-status"),
        timeout=5,
    )
    item = CarryLineageEdgeStatusRecord(
        status=reply.outcome.status,
        correlation_id=reply.result.correlation_id,
    )
    await deliver_carry_lineage_edge_status(channel, "feature-value-workflow", item)


async def deliver_carry_lineage_edge_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryLineageEdgeStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: CarryLineageEdgeStatusSink
    match kind:
        case "work-order-query":
            sink = CarryLineageEdgeStatusWorkOrderQuery(channel)
        case "feature-value-workflow":
            sink = CarryLineageEdgeStatusFeatureValueWorkflow(channel)
        case "label-set-calculation":
            sink = CarryLineageEdgeStatusLabelSetCalculation(channel)
        case _:
            sink = CarryLineageEdgeStatusLogOnly()
    await sink.forward(record)
