"""Push registered model message: reads acme.modelregistry.v1.RegisteredModelApprovalService/RejectRegisteredModel
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2 as datahub_v1_workspace_workflow_service_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2_grpc as datahub_v1_workspace_workflow_service_pb2_grpc
from acme.datasets.v1 import dataset_workflow_service_pb2 as datasets_v1_dataset_workflow_service_pb2
from acme.datasets.v1 import dataset_workflow_service_pb2_grpc as datasets_v1_dataset_workflow_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2 as modelregistry_v1_registered_model_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2_grpc as modelregistry_v1_registered_model_approval_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushRegisteredModelMessageRecord:
    """What push_registered_model_message keeps of each RejectRegisteredModel response."""

    message: str
    status: str
    result_message: str


class PushRegisteredModelMessageTarget(Protocol):
    """Where push_registered_model_message hands each record."""

    async def forward(self, record: PushRegisteredModelMessageRecord) -> None: ...


class PushRegisteredModelMessageDatasetWorkflow:
    """Passes records to acme.datasets.v1.DatasetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_workflow_service_pb2_grpc.DatasetWorkflowServiceStub(channel)

    @retry_transient
    async def forward(self, record: PushRegisteredModelMessageRecord) -> None:
        await self.stub.ResumeDatasetWorkflow(
            datasets_v1_dataset_workflow_service_pb2.ResumeDatasetWorkflowRequest(
                reason=record.result_message,
                details=datasets_v1_dataset_workflow_service_pb2.ResumeDatasetWorkflowRequest.Details(
                    initiated_by=record.message,
                ),
            ),
            timeout=30,
        )


class PushRegisteredModelMessageWorkspaceWorkflow:
    """Hands records to acme.datahub.v1.WorkspaceWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_workflow_service_pb2_grpc.WorkspaceWorkflowServiceStub(channel)

    async def forward(self, record: PushRegisteredModelMessageRecord) -> None:
        await self.stub.CancelWorkspaceWorkflow(
            datahub_v1_workspace_workflow_service_pb2.CancelWorkspaceWorkflowRequest(
                details=datahub_v1_workspace_workflow_service_pb2.CancelWorkspaceWorkflowRequest.Details(
                    step=record.status,
                ),
                workspace=datahub_v1_datahub_pb2.Workspace(workspace_id=record.result_message),
                reason=record.message,
            ),
            timeout=30,
        )


class PushRegisteredModelMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: PushRegisteredModelMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def push_registered_model_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelApprovalService/RejectRegisteredModel and hands what it keeps to
    the sink of its kind.
    """
    upstream = modelregistry_v1_registered_model_approval_service_pb2_grpc.RegisteredModelApprovalServiceStub(channel)
    found = await upstream.RejectRegisteredModel(
        modelregistry_v1_registered_model_approval_service_pb2.RejectRegisteredModelRequest(reason="default-push-registered-model-message"),
        timeout=30,
    )
    entry = PushRegisteredModelMessageRecord(
        message=found.outcome.message,
        status=found.outcome.status,
        result_message=found.result.message,
    )
    await dispatch_push_registered_model_message(channel, "dataset-workflow", entry)


async def dispatch_push_registered_model_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushRegisteredModelMessageRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PushRegisteredModelMessageLogOnly().forward
    if kind == "dataset-workflow":
        write = PushRegisteredModelMessageDatasetWorkflow(channel).forward
    elif kind == "workspace-workflow":
        write = PushRegisteredModelMessageWorkspaceWorkflow(channel).forward
    await write(record)
