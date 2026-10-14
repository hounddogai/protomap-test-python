"""Export pipeline run workflow subject: reads acme.pipelines.v1.PipelineRunWorkflowService/PausePipelineRunWorkflow
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.notifications.v1 import (
    notification_validation_service_pb2 as notifications_v1_notification_validation_service_pb2,
)
from acme.notifications.v1 import (
    notification_validation_service_pb2_grpc as notifications_v1_notification_validation_service_pb2_grpc,
)
from acme.notifications.v1 import notifications_pb2 as notifications_v1_notifications_pb2
from acme.pipelines.v1 import pipeline_run_query_service_pb2 as pipelines_v1_pipeline_run_query_service_pb2
from acme.pipelines.v1 import pipeline_run_query_service_pb2_grpc as pipelines_v1_pipeline_run_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_workflow_service_pb2 as pipelines_v1_pipeline_run_workflow_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_workflow_service_pb2_grpc as pipelines_v1_pipeline_run_workflow_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportPipelineRunWorkflowSubjectRecord:
    """What export_pipeline_run_workflow_subject keeps of each PausePipelineRunWorkflow response."""

    subject: str
    correlation_id: str
    message: str
    result_message: str


class ExportPipelineRunWorkflowSubjectSink(Protocol):
    """Where export_pipeline_run_workflow_subject hands each record."""

    async def forward(self, record: ExportPipelineRunWorkflowSubjectRecord) -> None: ...


class ExportPipelineRunWorkflowSubjectPipelineRunQuery:
    """Sends records to acme.pipelines.v1.PipelineRunQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_query_service_pb2_grpc.PipelineRunQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportPipelineRunWorkflowSubjectRecord) -> None:
        await self.stub.BrowsePipelineRuns(
            pipelines_v1_pipeline_run_query_service_pb2.BrowsePipelineRunsRequest(
                filter=pipelines_v1_pipeline_run_query_service_pb2.BrowsePipelineRunsRequest.Filter(
                    query=record.correlation_id,
                    region=record.subject,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.result_message),
            ),
            timeout=10,
        )


class ExportPipelineRunWorkflowSubjectNotificationValidation:
    """Hands records to acme.notifications.v1.NotificationValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_validation_service_pb2_grpc.NotificationValidationServiceStub(channel)

    async def forward(self, record: ExportPipelineRunWorkflowSubjectRecord) -> None:
        await self.stub.LintNotifications(
            notifications_v1_notification_validation_service_pb2.LintNotificationsRequest(
                details=notifications_v1_notification_validation_service_pb2.LintNotificationsRequest.Details(
                    locale=record.subject,
                ),
                notification=notifications_v1_notifications_pb2.Notification(
                    subject=record.correlation_id,
                    notification_id=record.result_message,
                ),
            ),
            timeout=10,
        )


async def export_pipeline_run_workflow_subject(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunWorkflowService/PausePipelineRunWorkflow and hands what it keeps to the
    sink of its kind.
    """
    reader = pipelines_v1_pipeline_run_workflow_service_pb2_grpc.PipelineRunWorkflowServiceStub(channel)
    got = await reader.PausePipelineRunWorkflow(
        pipelines_v1_pipeline_run_workflow_service_pb2.PausePipelineRunWorkflowRequest(reason="live-export-pipeline-run-workflow-subject"),
        timeout=10,
    )
    item = ExportPipelineRunWorkflowSubjectRecord(
        subject=got.pipeline_run.subject,
        correlation_id=normalize(got.result.correlation_id),
        message=got.outcome.message,
        result_message=got.result.message,
    )
    sinks: dict[str, ExportPipelineRunWorkflowSubjectSink] = {
        "pipeline-run-query": ExportPipelineRunWorkflowSubjectPipelineRunQuery(channel),
        "notification-validation": ExportPipelineRunWorkflowSubjectNotificationValidation(channel),
    }
    sink = sinks.get(os.environ.get("EXPORT_PIPELINE_RUN_WORKFLOW_SUBJECT_TARGET", ""))
    if sink is None:
        return
    await sink.forward(item)
