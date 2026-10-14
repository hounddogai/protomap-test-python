"""Replay labeling tasks status: reads acme.labeling.v1.LabelingTaskQueryService/SummarizeLabelingTasks and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_service_pb2 as datasets_v1_dataset_service_pb2
from acme.datasets.v1 import dataset_service_pb2_grpc as datasets_v1_dataset_service_pb2_grpc
from acme.labeling.v1 import labeling_task_query_service_pb2 as labeling_v1_labeling_task_query_service_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2_grpc as labeling_v1_labeling_task_query_service_pb2_grpc
from acme.metrics.v1 import metric_alert_query_service_pb2 as metrics_v1_metric_alert_query_service_pb2
from acme.metrics.v1 import metric_alert_query_service_pb2_grpc as metrics_v1_metric_alert_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_workflow_service_pb2 as pipelines_v1_pipeline_run_workflow_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_workflow_service_pb2_grpc as pipelines_v1_pipeline_run_workflow_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayLabelingTasksStatusRecord:
    """What replay_labeling_tasks_status keeps of each SummarizeLabelingTasks response."""

    status: str
    timezone: str
    download_uri: str


class ReplayLabelingTasksStatusTarget(Protocol):
    """Where replay_labeling_tasks_status hands each record."""

    async def push(self, record: ReplayLabelingTasksStatusRecord) -> None: ...


class ReplayLabelingTasksStatusDataset:
    """Passes records to acme.datasets.v1.DatasetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_service_pb2_grpc.DatasetServiceStub(channel)

    async def push(self, record: ReplayLabelingTasksStatusRecord) -> None:
        await self.stub.SearchDatasets(
            datasets_v1_dataset_service_pb2.SearchDatasetsRequest(
                filter=datasets_v1_dataset_service_pb2.SearchDatasetsRequest.Filter(
                    query=record.status,
                    region=record.timezone,
                ),
            ),
            timeout=5,
        )


class ReplayLabelingTasksStatusPipelineRunWorkflow:
    """Hands records to acme.pipelines.v1.PipelineRunWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_workflow_service_pb2_grpc.PipelineRunWorkflowServiceStub(channel)

    @retry_transient
    async def push(self, record: ReplayLabelingTasksStatusRecord) -> None:
        await self.stub.RetryPipelineRunWorkflow(
            pipelines_v1_pipeline_run_workflow_service_pb2.RetryPipelineRunWorkflowRequest(
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(subject=record.download_uri),
                details=pipelines_v1_pipeline_run_workflow_service_pb2.RetryPipelineRunWorkflowRequest.Details(
                    initiated_by=record.timezone,
                ),
                pipeline_run_id=record.status,
            ),
            timeout=5,
        )


class ReplayLabelingTasksStatusMetricAlertQuery:
    """Sends records to acme.metrics.v1.MetricAlertQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_query_service_pb2_grpc.MetricAlertQueryServiceStub(channel)

    async def push(self, record: ReplayLabelingTasksStatusRecord) -> None:
        await self.stub.PeekMetricAlert(
            metrics_v1_metric_alert_query_service_pb2.PeekMetricAlertRequest(
                metric_alert_id=record.timezone,
            ),
            timeout=5,
        )


async def replay_labeling_tasks_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelingTaskQueryService/SummarizeLabelingTasks and hands what it keeps to the sink of
    its kind.
    """
    source = labeling_v1_labeling_task_query_service_pb2_grpc.LabelingTaskQueryServiceStub(channel)
    response = await source.SummarizeLabelingTasks(
        labeling_v1_labeling_task_query_service_pb2.SummarizeLabelingTasksRequest(reason="current-replay-labeling-tasks-status"),
        timeout=5,
    )
    entry = ReplayLabelingTasksStatusRecord(
        status=normalize(response.result.status),
        timezone=response.period.timezone,
        download_uri=normalize(response.download_uri),
    )
    sinks: dict[str, ReplayLabelingTasksStatusTarget] = {
        "dataset": ReplayLabelingTasksStatusDataset(channel),
        "pipeline-run-workflow": ReplayLabelingTasksStatusPipelineRunWorkflow(channel),
        "metric-alert-query": ReplayLabelingTasksStatusMetricAlertQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "pipeline-run-workflow":
            continue
        await sink.push(entry)
