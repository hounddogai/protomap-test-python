"""Route lineage node workflow id: reads acme.lineage.v1.LineageNodeWorkflowService/CancelLineageNodeWorkflow and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.audit.v1 import audit_event_validation_service_pb2 as audit_v1_audit_event_validation_service_pb2
from acme.audit.v1 import audit_event_validation_service_pb2_grpc as audit_v1_audit_event_validation_service_pb2_grpc
from acme.customers.v1 import customer_approval_service_pb2 as customers_v1_customer_approval_service_pb2
from acme.customers.v1 import customer_approval_service_pb2_grpc as customers_v1_customer_approval_service_pb2_grpc
from acme.lineage.v1 import lineage_node_workflow_service_pb2 as lineage_v1_lineage_node_workflow_service_pb2
from acme.lineage.v1 import lineage_node_workflow_service_pb2_grpc as lineage_v1_lineage_node_workflow_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RouteLineageNodeWorkflowIdRecord:
    """What route_lineage_node_workflow_id keeps of each CancelLineageNodeWorkflow response."""

    parent_id: str
    correlation_id: str


class RouteLineageNodeWorkflowIdDestination(Protocol):
    """Where route_lineage_node_workflow_id hands each record."""

    async def write(self, record: RouteLineageNodeWorkflowIdRecord) -> None: ...


class RouteLineageNodeWorkflowIdCustomerApproval:
    """Sends records to acme.customers.v1.CustomerApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_approval_service_pb2_grpc.CustomerApprovalServiceStub(channel)

    @retry_transient
    async def write(self, record: RouteLineageNodeWorkflowIdRecord) -> None:
        await self.stub.ListPendingCustomers(
            customers_v1_customer_approval_service_pb2.ListPendingCustomersRequest(
                order_by=record.correlation_id,
            ),
            timeout=15,
        )


class RouteLineageNodeWorkflowIdAuditEventValidation:
    """Hands records to acme.audit.v1.AuditEventValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = audit_v1_audit_event_validation_service_pb2_grpc.AuditEventValidationServiceStub(channel)

    @retry_transient
    async def write(self, record: RouteLineageNodeWorkflowIdRecord) -> None:
        await self.stub.ScoreAuditEvent(
            audit_v1_audit_event_validation_service_pb2.ScoreAuditEventRequest(
                audit_event_id=record.parent_id,
            ),
            timeout=15,
        )


async def route_lineage_node_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageNodeWorkflowService/CancelLineageNodeWorkflow and hands what it keeps to the
    sink of its kind.
    """
    source = lineage_v1_lineage_node_workflow_service_pb2_grpc.LineageNodeWorkflowServiceStub(channel)
    found = await source.CancelLineageNodeWorkflow(
        lineage_v1_lineage_node_workflow_service_pb2.CancelLineageNodeWorkflowRequest(lineage_node_id="default-route-lineage-node-workflow-id"),
        timeout=15,
    )
    row = RouteLineageNodeWorkflowIdRecord(
        parent_id=found.lineage_node.parent_id,
        correlation_id=found.result.correlation_id,
    )
    sinks: dict[str, RouteLineageNodeWorkflowIdDestination] = {
        "customer-approval": RouteLineageNodeWorkflowIdCustomerApproval(channel),
        "audit-event-validation": RouteLineageNodeWorkflowIdAuditEventValidation(channel),
    }
    await route_route_lineage_node_workflow_id(row, "customer-approval", sinks)


async def route_route_lineage_node_workflow_id(
    record: RouteLineageNodeWorkflowIdRecord,
    kind: str,
    sinks: dict[str,
    RouteLineageNodeWorkflowIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.write(record)
