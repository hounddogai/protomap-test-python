"""Relay deployment message: reads acme.modelregistry.v1.DeploymentLifecycleService/ExpireDeployment and hands what
it keeps to acme.datasets.v1.DatasetApprovalService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.datasets.v1 import dataset_approval_service_pb2 as datasets_v1_dataset_approval_service_pb2
from acme.datasets.v1 import dataset_approval_service_pb2_grpc as datasets_v1_dataset_approval_service_pb2_grpc
from acme.modelregistry.v1 import deployment_lifecycle_service_pb2 as modelregistry_v1_deployment_lifecycle_service_pb2
from acme.modelregistry.v1 import (
    deployment_lifecycle_service_pb2_grpc as modelregistry_v1_deployment_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayDeploymentMessageRecord:
    """What relay_deployment_message keeps of each ExpireDeployment response."""

    message: str
    outcome_message: str
    title: str
    status: str


class RelayDeploymentMessageDatasetApproval:
    """Hands records to acme.datasets.v1.DatasetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_approval_service_pb2_grpc.DatasetApprovalServiceStub(channel)

    async def deliver(self, record: RelayDeploymentMessageRecord) -> None:
        await self.stub.EscalateDataset(
            datasets_v1_dataset_approval_service_pb2.EscalateDatasetRequest(
                details=datasets_v1_dataset_approval_service_pb2.EscalateDatasetRequest.Details(
                    comment=record.status,
                    approver_email=record.title,
                ),
                dataset_id=record.outcome_message,
            ),
            timeout=30,
        )


async def relay_deployment_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentLifecycleService/ExpireDeployment and hands what it keeps to
    acme.datasets.v1.DatasetApprovalService.
    """
    origin = modelregistry_v1_deployment_lifecycle_service_pb2_grpc.DeploymentLifecycleServiceStub(channel)
    got = await origin.ExpireDeployment(
        modelregistry_v1_deployment_lifecycle_service_pb2.ExpireDeploymentRequest(reason="primary-relay-deployment-message"),
        timeout=30,
    )
    record = RelayDeploymentMessageRecord(
        message=got.result.message,
        outcome_message=got.outcome.message,
        title=got.deployment.title,
        status=normalize(got.result.status),
    )
    await RelayDeploymentMessageDatasetApproval(channel).deliver(record)
