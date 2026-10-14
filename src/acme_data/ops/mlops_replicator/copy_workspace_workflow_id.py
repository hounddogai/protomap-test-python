"""Copy workspace workflow id: reads acme.datahub.v1.WorkspaceWorkflowService/StartWorkspaceWorkflow and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import customer_service_pb2 as customers_v1_customer_service_pb2
from acme.customers.v1 import customer_service_pb2_grpc as customers_v1_customer_service_pb2_grpc
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2 as datahub_v1_workspace_workflow_service_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2_grpc as datahub_v1_workspace_workflow_service_pb2_grpc
from acme.labeling.v1 import label_set_workflow_service_pb2 as labeling_v1_label_set_workflow_service_pb2
from acme.labeling.v1 import label_set_workflow_service_pb2_grpc as labeling_v1_label_set_workflow_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CopyWorkspaceWorkflowIdRecord:
    """What copy_workspace_workflow_id keeps of each StartWorkspaceWorkflow response."""

    correlation_id: str
    message: str
    status: str


class CopyWorkspaceWorkflowIdWriter(Protocol):
    """Where copy_workspace_workflow_id hands each record."""

    async def send(self, record: CopyWorkspaceWorkflowIdRecord) -> None: ...


class CopyWorkspaceWorkflowIdLabelSetWorkflow:
    """Writes records to acme.labeling.v1.LabelSetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_workflow_service_pb2_grpc.LabelSetWorkflowServiceStub(channel)

    async def send(self, record: CopyWorkspaceWorkflowIdRecord) -> None:
        await self.stub.InspectLabelSetWorkflow(
            labeling_v1_label_set_workflow_service_pb2.InspectLabelSetWorkflowRequest(
                label_set_id=record.message,
            ),
            timeout=30,
        )


class CopyWorkspaceWorkflowIdCustomer:
    """Sends records to acme.customers.v1.CustomerService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_service_pb2_grpc.CustomerServiceStub(channel)

    async def send(self, record: CopyWorkspaceWorkflowIdRecord) -> None:
        await self.stub.UpdateCustomer(
            customers_v1_customer_service_pb2.UpdateCustomerRequest(
                customer=customers_v1_customers_pb2.Customer(customer_id=record.status),
            ),
            timeout=30,
        )


async def copy_workspace_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.WorkspaceWorkflowService/StartWorkspaceWorkflow and hands what it keeps to the sink of
    its kind.
    """
    reader = datahub_v1_workspace_workflow_service_pb2_grpc.WorkspaceWorkflowServiceStub(channel)
    reply = await reader.StartWorkspaceWorkflow(
        datahub_v1_workspace_workflow_service_pb2.StartWorkspaceWorkflowRequest(reason="current-copy-workspace-workflow-id"),
        timeout=30,
    )
    row = CopyWorkspaceWorkflowIdRecord(
        correlation_id=reply.result.correlation_id,
        message=reply.outcome.message,
        status=normalize(reply.result.status),
    )
    sinks: list[CopyWorkspaceWorkflowIdWriter] = [
        CopyWorkspaceWorkflowIdLabelSetWorkflow(channel),
        CopyWorkspaceWorkflowIdCustomer(channel),
    ]
    await sinks[1].send(row)
