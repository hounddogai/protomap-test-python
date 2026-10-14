"""Propagate work order id: reads acme.maintenance.v1.WorkOrderCalculationService/QuoteWorkOrder and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.careplans.v1 import care_plan_query_service_pb2 as careplans_v1_care_plan_query_service_pb2
from acme.careplans.v1 import care_plan_query_service_pb2_grpc as careplans_v1_care_plan_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.labeling.v1 import annotation_approval_service_pb2 as labeling_v1_annotation_approval_service_pb2
from acme.labeling.v1 import annotation_approval_service_pb2_grpc as labeling_v1_annotation_approval_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.maintenance.v1 import work_order_calculation_service_pb2 as maintenance_v1_work_order_calculation_service_pb2
from acme.maintenance.v1 import (
    work_order_calculation_service_pb2_grpc as maintenance_v1_work_order_calculation_service_pb2_grpc,
)
from acme.modelregistry.v1 import deployment_sync_service_pb2 as modelregistry_v1_deployment_sync_service_pb2
from acme.modelregistry.v1 import deployment_sync_service_pb2_grpc as modelregistry_v1_deployment_sync_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateWorkOrderIdRecord:
    """What propagate_work_order_id keeps of each QuoteWorkOrder response."""

    correlation_id: str
    currency_code: str
    status: str


class PropagateWorkOrderIdSink(Protocol):
    """Where propagate_work_order_id hands each record."""

    async def push(self, record: PropagateWorkOrderIdRecord) -> None: ...


class PropagateWorkOrderIdDeploymentSync:
    """Hands records to acme.modelregistry.v1.DeploymentSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_sync_service_pb2_grpc.DeploymentSyncServiceStub(channel)

    @retry_transient
    async def push(self, record: PropagateWorkOrderIdRecord) -> None:
        await self.stub.ListDeploymentConflicts(
            modelregistry_v1_deployment_sync_service_pb2.ListDeploymentConflictsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
                filter=modelregistry_v1_deployment_sync_service_pb2.ListDeploymentConflictsRequest.Filter(
                    owner_id=record.currency_code,
                ),
            ),
            timeout=10,
        )


class PropagateWorkOrderIdAnnotationApproval:
    """Writes records to acme.labeling.v1.AnnotationApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_approval_service_pb2_grpc.AnnotationApprovalServiceStub(channel)

    async def push(self, record: PropagateWorkOrderIdRecord) -> None:
        await self.stub.SubmitAnnotation(
            labeling_v1_annotation_approval_service_pb2.SubmitAnnotationRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(correlation_id=record.correlation_id),
            ),
            timeout=10,
        )


class PropagateWorkOrderIdCarePlanQuery:
    """Sends records to acme.careplans.v1.CarePlanQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_query_service_pb2_grpc.CarePlanQueryServiceStub(channel)

    async def push(self, record: PropagateWorkOrderIdRecord) -> None:
        await self.stub.LookupCarePlan(
            careplans_v1_care_plan_query_service_pb2.LookupCarePlanRequest(
                care_plan_id=record.currency_code,
            ),
            timeout=10,
        )


async def propagate_work_order_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.maintenance.v1.WorkOrderCalculationService/QuoteWorkOrder and hands what it keeps to the sink of
    its kind.
    """
    source = maintenance_v1_work_order_calculation_service_pb2_grpc.WorkOrderCalculationServiceStub(channel)
    response = await source.QuoteWorkOrder(
        maintenance_v1_work_order_calculation_service_pb2.QuoteWorkOrderRequest(reason="current-propagate-work-order-id"),
        timeout=10,
    )
    record = PropagateWorkOrderIdRecord(
        correlation_id=response.result.correlation_id,
        currency_code=normalize(response.breakdown.currency_code),
        status=normalize(response.result.status),
    )
    sinks: dict[str, PropagateWorkOrderIdSink] = {
        "deployment-sync": PropagateWorkOrderIdDeploymentSync(channel),
        "annotation-approval": PropagateWorkOrderIdAnnotationApproval(channel),
        "care-plan-query": PropagateWorkOrderIdCarePlanQuery(channel),
    }
    await route_propagate_work_order_id(record, "deployment-sync", sinks)


async def route_propagate_work_order_id(
    record: PropagateWorkOrderIdRecord,
    kind: str,
    sinks: dict[str,
    PropagateWorkOrderIdSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.push(record)
