"""Sync pipeline step expiry status: reads acme.pipelines.v1.PipelineStepLifecycleService/SchedulePipelineStepExpiry
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import data_share_notification_service_pb2 as datahub_v1_data_share_notification_service_pb2
from acme.datahub.v1 import (
    data_share_notification_service_pb2_grpc as datahub_v1_data_share_notification_service_pb2_grpc,
)
from acme.datahub.v1 import notebook_integration_service_pb2 as datahub_v1_notebook_integration_service_pb2
from acme.datahub.v1 import notebook_integration_service_pb2_grpc as datahub_v1_notebook_integration_service_pb2_grpc
from acme.modelregistry.v1 import deployment_lifecycle_service_pb2 as modelregistry_v1_deployment_lifecycle_service_pb2
from acme.modelregistry.v1 import (
    deployment_lifecycle_service_pb2_grpc as modelregistry_v1_deployment_lifecycle_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_lifecycle_service_pb2 as pipelines_v1_pipeline_step_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2 as recommendations_v1_interaction_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2_grpc as recommendations_v1_interaction_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncPipelineStepExpiryStatusRecord:
    """What sync_pipeline_step_expiry_status keeps of each SchedulePipelineStepExpiry response."""

    status: str
    reference_id: str
    description: str


class SyncPipelineStepExpiryStatusDestination(Protocol):
    """Where sync_pipeline_step_expiry_status hands each record."""

    async def write(self, record: SyncPipelineStepExpiryStatusRecord) -> None: ...


class SyncPipelineStepExpiryStatusInteractionCalculation:
    """Passes records to acme.recommendations.v1.InteractionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_calculation_service_pb2_grpc.InteractionCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def write(self, record: SyncPipelineStepExpiryStatusRecord) -> None:
        await self.stub.ExplainInteractionCalculation(
            recommendations_v1_interaction_calculation_service_pb2.ExplainInteractionCalculationRequest(
                reason=record.status,
            ),
            timeout=5,
        )


class SyncPipelineStepExpiryStatusDeploymentLifecycle:
    """Hands records to acme.modelregistry.v1.DeploymentLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_lifecycle_service_pb2_grpc.DeploymentLifecycleServiceStub(channel)

    @retry_transient
    async def write(self, record: SyncPipelineStepExpiryStatusRecord) -> None:
        await self.stub.ActivateDeployment(
            modelregistry_v1_deployment_lifecycle_service_pb2.ActivateDeploymentRequest(
                details=modelregistry_v1_deployment_lifecycle_service_pb2.ActivateDeploymentRequest.Details(
                    reason_code=record.status,
                ),
                reason=record.description,
            ),
            timeout=5,
        )


class SyncPipelineStepExpiryStatusNotebookIntegration:
    """Writes records to acme.datahub.v1.NotebookIntegrationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_integration_service_pb2_grpc.NotebookIntegrationServiceStub(channel)

    async def write(self, record: SyncPipelineStepExpiryStatusRecord) -> None:
        await self.stub.DisconnectNotebookSource(
            datahub_v1_notebook_integration_service_pb2.DisconnectNotebookSourceRequest(
                notebook_id=record.description,
            ),
            timeout=5,
        )


class SyncPipelineStepExpiryStatusDataShareNotification:
    """Passes records to acme.datahub.v1.DataShareNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_notification_service_pb2_grpc.DataShareNotificationServiceStub(channel)

    async def write(self, record: SyncPipelineStepExpiryStatusRecord) -> None:
        await self.stub.ListDataShareSubscriptions(
            datahub_v1_data_share_notification_service_pb2.ListDataShareSubscriptionsRequest(
                filter=datahub_v1_data_share_notification_service_pb2.ListDataShareSubscriptionsRequest.Filter(
                    region=record.reference_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.description),
            ),
            timeout=5,
        )


async def sync_pipeline_step_expiry_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineStepLifecycleService/SchedulePipelineStepExpiry and hands what it keeps to
    the sink of its kind.
    """
    reader = pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc.PipelineStepLifecycleServiceStub(channel)
    response = await reader.SchedulePipelineStepExpiry(
        pipelines_v1_pipeline_step_lifecycle_service_pb2.SchedulePipelineStepExpiryRequest(reason="default-sync-pipeline-step-expiry-status"),
        timeout=5,
    )
    row = SyncPipelineStepExpiryStatusRecord(
        status=response.result.status,
        reference_id=normalize(response.outcome.reference_id),
        description=response.pipeline_step.description,
    )
    sinks: dict[str, SyncPipelineStepExpiryStatusDestination] = {
        "interaction-calculation": SyncPipelineStepExpiryStatusInteractionCalculation(channel),
        "deployment-lifecycle": SyncPipelineStepExpiryStatusDeploymentLifecycle(channel),
        "notebook-integration": SyncPipelineStepExpiryStatusNotebookIntegration(channel),
        "data-share-notification": SyncPipelineStepExpiryStatusDataShareNotification(channel),
    }
    sink = sinks.get(os.environ.get("SYNC_PIPELINE_STEP_EXPIRY_STATUS_TARGET", ""))
    if sink is None:
        return
    await sink.write(row)
