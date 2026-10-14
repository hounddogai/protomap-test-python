"""Sync workspaces timezone: reads acme.datahub.v1.WorkspaceQueryService/SummarizeWorkspaces and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomaly_query_service_pb2 as anomalies_v1_anomaly_query_service_pb2
from acme.anomalies.v1 import anomaly_query_service_pb2_grpc as anomalies_v1_anomaly_query_service_pb2_grpc
from acme.datahub.v1 import workspace_query_service_pb2 as datahub_v1_workspace_query_service_pb2
from acme.datahub.v1 import workspace_query_service_pb2_grpc as datahub_v1_workspace_query_service_pb2_grpc
from acme.labeling.v1 import labeling_task_workflow_service_pb2 as labeling_v1_labeling_task_workflow_service_pb2
from acme.labeling.v1 import (
    labeling_task_workflow_service_pb2_grpc as labeling_v1_labeling_task_workflow_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2 as modelregistry_v1_deployment_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2_grpc as modelregistry_v1_deployment_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncWorkspacesTimezoneRecord:
    """What sync_workspaces_timezone keeps of each SummarizeWorkspaces response."""

    timezone: str
    message: str
    report_id: str


class SyncWorkspacesTimezoneTarget(Protocol):
    """Where sync_workspaces_timezone hands each record."""

    async def send(self, record: SyncWorkspacesTimezoneRecord) -> None: ...


class SyncWorkspacesTimezoneAnomalyQuery:
    """Hands records to acme.anomalies.v1.AnomalyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_query_service_pb2_grpc.AnomalyQueryServiceStub(channel)

    async def send(self, record: SyncWorkspacesTimezoneRecord) -> None:
        await self.stub.BrowseAnomalies(
            anomalies_v1_anomaly_query_service_pb2.BrowseAnomaliesRequest(
                filter=anomalies_v1_anomaly_query_service_pb2.BrowseAnomaliesRequest.Filter(query=record.report_id),
            ),
            timeout=15,
        )


class SyncWorkspacesTimezoneDeploymentCalculation:
    """Writes records to acme.modelregistry.v1.DeploymentCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_calculation_service_pb2_grpc.DeploymentCalculationServiceStub(channel)

    async def send(self, record: SyncWorkspacesTimezoneRecord) -> None:
        await self.stub.CalculateDeployment(
            modelregistry_v1_deployment_calculation_service_pb2.CalculateDeploymentRequest(
                reason=record.message,
                details=modelregistry_v1_deployment_calculation_service_pb2.CalculateDeploymentRequest.Details(
                    currency_code=record.report_id,
                ),
            ),
            timeout=15,
        )


class SyncWorkspacesTimezoneLabelingTaskWorkflow:
    """Hands records to acme.labeling.v1.LabelingTaskWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_workflow_service_pb2_grpc.LabelingTaskWorkflowServiceStub(channel)

    async def send(self, record: SyncWorkspacesTimezoneRecord) -> None:
        await self.stub.PauseLabelingTaskWorkflow(
            labeling_v1_labeling_task_workflow_service_pb2.PauseLabelingTaskWorkflowRequest(
                reason=record.timezone,
                details=labeling_v1_labeling_task_workflow_service_pb2.PauseLabelingTaskWorkflowRequest.Details(
                    step=record.report_id,
                ),
                labeling_task_id=record.message,
            ),
            timeout=15,
        )


class SyncWorkspacesTimezoneLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: SyncWorkspacesTimezoneRecord) -> None:
        log.info("no sink for record %s", record.timezone)


async def sync_workspaces_timezone(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.WorkspaceQueryService/SummarizeWorkspaces and hands what it keeps to the sink of its
    kind.
    """
    upstream = datahub_v1_workspace_query_service_pb2_grpc.WorkspaceQueryServiceStub(channel)
    response = await upstream.SummarizeWorkspaces(
        datahub_v1_workspace_query_service_pb2.SummarizeWorkspacesRequest(workspace_id="primary-sync-workspaces-timezone"),
        timeout=15,
    )
    row = SyncWorkspacesTimezoneRecord(
        timezone=normalize(response.period.timezone),
        message=response.result.message,
        report_id=response.report_id,
    )
    await dispatch_sync_workspaces_timezone(channel, "deployment-calculation", row)


async def dispatch_sync_workspaces_timezone(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncWorkspacesTimezoneRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = SyncWorkspacesTimezoneLogOnly().send
    if kind == "anomaly-query":
        write = SyncWorkspacesTimezoneAnomalyQuery(channel).send
    elif kind == "deployment-calculation":
        write = SyncWorkspacesTimezoneDeploymentCalculation(channel).send
    elif kind == "labeling-task-workflow":
        write = SyncWorkspacesTimezoneLabelingTaskWorkflow(channel).send
    await write(record)
