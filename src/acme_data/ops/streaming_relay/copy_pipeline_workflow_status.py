"""Copy pipeline workflow status: reads acme.pipelines.v1.PipelineWorkflowService/InspectPipelineWorkflow and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.admissions.v1 import admission_service_pb2 as admissions_v1_admission_service_pb2
from acme.admissions.v1 import admission_service_pb2_grpc as admissions_v1_admission_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_lifecycle_service_pb2 as pipelines_v1_pipeline_run_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_workflow_service_pb2 as pipelines_v1_pipeline_workflow_service_pb2
from acme.pipelines.v1 import pipeline_workflow_service_pb2_grpc as pipelines_v1_pipeline_workflow_service_pb2_grpc
from acme.webhooks.v1 import webhook_endpoint_service_pb2 as webhooks_v1_webhook_endpoint_service_pb2
from acme.webhooks.v1 import webhook_endpoint_service_pb2_grpc as webhooks_v1_webhook_endpoint_service_pb2_grpc


@dataclass(frozen=True)
class CopyPipelineWorkflowStatusRecord:
    """What copy_pipeline_workflow_status keeps of each InspectPipelineWorkflow response."""

    status: str
    pipeline_id: str
    message: str


class CopyPipelineWorkflowStatusWriter(Protocol):
    """Where copy_pipeline_workflow_status hands each record."""

    async def write(self, record: CopyPipelineWorkflowStatusRecord) -> None: ...


class CopyPipelineWorkflowStatusPipelineRunLifecycle:
    """Writes records to acme.pipelines.v1.PipelineRunLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc.PipelineRunLifecycleServiceStub(channel)

    async def write(self, record: CopyPipelineWorkflowStatusRecord) -> None:
        await self.stub.SuspendPipelineRun(
            pipelines_v1_pipeline_run_lifecycle_service_pb2.SuspendPipelineRunRequest(
                pipeline_run_id=record.pipeline_id,
            ),
            timeout=30,
        )


class CopyPipelineWorkflowStatusWebhookEndpoint:
    """Writes records to acme.webhooks.v1.WebhookEndpointService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = webhooks_v1_webhook_endpoint_service_pb2_grpc.WebhookEndpointServiceStub(channel)

    async def write(self, record: CopyPipelineWorkflowStatusRecord) -> None:
        await self.stub.ListWebhookEndpoints(
            webhooks_v1_webhook_endpoint_service_pb2.ListWebhookEndpointsRequest(
                filter=webhooks_v1_webhook_endpoint_service_pb2.ListWebhookEndpointsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=30,
        )


class CopyPipelineWorkflowStatusAdmissionQuery:
    """Hands records to acme.admissions.v1.AdmissionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)

    async def write(self, record: CopyPipelineWorkflowStatusRecord) -> None:
        await self.stub.LookupAdmission(
            admissions_v1_admission_query_service_pb2.LookupAdmissionRequest(
                admission_id=record.status,
            ),
            timeout=30,
        )


class CopyPipelineWorkflowStatusAdmission:
    """Sends records to acme.admissions.v1.AdmissionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_service_pb2_grpc.AdmissionServiceStub(channel)

    async def write(self, record: CopyPipelineWorkflowStatusRecord) -> None:
        await self.stub.SearchAdmissions(
            admissions_v1_admission_service_pb2.SearchAdmissionsRequest(
                filter=admissions_v1_admission_service_pb2.SearchAdmissionsRequest.Filter(region=record.status),
            ),
            timeout=30,
        )


async def copy_pipeline_workflow_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineWorkflowService/InspectPipelineWorkflow and hands what it keeps to the sink
    of its kind.
    """
    reader = pipelines_v1_pipeline_workflow_service_pb2_grpc.PipelineWorkflowServiceStub(channel)
    found = await reader.InspectPipelineWorkflow(
        pipelines_v1_pipeline_workflow_service_pb2.InspectPipelineWorkflowRequest(pipeline_id="nightly-copy-pipeline-workflow-status"),
        timeout=30,
    )
    entry = CopyPipelineWorkflowStatusRecord(
        status=found.result.status,
        pipeline_id=found.pipeline.pipeline_id,
        message=found.result.message,
    )
    sinks: dict[str, CopyPipelineWorkflowStatusWriter] = {
        "pipeline-run-lifecycle": CopyPipelineWorkflowStatusPipelineRunLifecycle(channel),
        "webhook-endpoint": CopyPipelineWorkflowStatusWebhookEndpoint(channel),
        "admission-query": CopyPipelineWorkflowStatusAdmissionQuery(channel),
        "admission": CopyPipelineWorkflowStatusAdmission(channel),
    }
    for kind, sink in sinks.items():
        if kind != "webhook-endpoint":
            continue
        await sink.write(entry)
