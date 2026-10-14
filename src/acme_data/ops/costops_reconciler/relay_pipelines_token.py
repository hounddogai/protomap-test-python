"""Relay pipelines token: reads acme.pipelines.v1.PipelineQueryService/BrowsePipelines and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import notebook_query_service_pb2 as datahub_v1_notebook_query_service_pb2
from acme.datahub.v1 import notebook_query_service_pb2_grpc as datahub_v1_notebook_query_service_pb2_grpc
from acme.datahub.v1 import workspace_workflow_service_pb2 as datahub_v1_workspace_workflow_service_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2_grpc as datahub_v1_workspace_workflow_service_pb2_grpc
from acme.datasets.v1 import dataset_workflow_service_pb2 as datasets_v1_dataset_workflow_service_pb2
from acme.datasets.v1 import dataset_workflow_service_pb2_grpc as datasets_v1_dataset_workflow_service_pb2_grpc
from acme.pipelines.v1 import pipeline_query_service_pb2 as pipelines_v1_pipeline_query_service_pb2
from acme.pipelines.v1 import pipeline_query_service_pb2_grpc as pipelines_v1_pipeline_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayPipelinesTokenRecord:
    """What relay_pipelines_token keeps of each BrowsePipelines response."""

    next_page_token: str
    correlation_id: str
    message: str


class RelayPipelinesTokenSink(Protocol):
    """Where relay_pipelines_token hands each record."""

    async def forward(self, record: RelayPipelinesTokenRecord) -> None: ...


class RelayPipelinesTokenDatasetWorkflow:
    """Sends records to acme.datasets.v1.DatasetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_workflow_service_pb2_grpc.DatasetWorkflowServiceStub(channel)

    @retry_transient
    async def forward(self, record: RelayPipelinesTokenRecord) -> None:
        await self.stub.PauseDatasetWorkflow(
            datasets_v1_dataset_workflow_service_pb2.PauseDatasetWorkflowRequest(
                details=datasets_v1_dataset_workflow_service_pb2.PauseDatasetWorkflowRequest.Details(
                    initiated_by=record.correlation_id,
                    step=record.message,
                ),
                dataset_id=record.next_page_token,
            ),
            timeout=5,
        )


class RelayPipelinesTokenWorkspaceWorkflow:
    """Passes records to acme.datahub.v1.WorkspaceWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_workflow_service_pb2_grpc.WorkspaceWorkflowServiceStub(channel)

    async def forward(self, record: RelayPipelinesTokenRecord) -> None:
        await self.stub.ResumeWorkspaceWorkflow(
            datahub_v1_workspace_workflow_service_pb2.ResumeWorkspaceWorkflowRequest(
                workspace_id=record.message,
            ),
            timeout=5,
        )


class RelayPipelinesTokenNotebookQuery:
    """Writes records to acme.datahub.v1.NotebookQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_query_service_pb2_grpc.NotebookQueryServiceStub(channel)

    async def forward(self, record: RelayPipelinesTokenRecord) -> None:
        await self.stub.BrowseNotebooks(
            datahub_v1_notebook_query_service_pb2.BrowseNotebooksRequest(
                filter=datahub_v1_notebook_query_service_pb2.BrowseNotebooksRequest.Filter(
                    owner_id=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=5,
        )


async def relay_pipelines_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineQueryService/BrowsePipelines and hands what it keeps to the sink of its kind."""
    upstream = pipelines_v1_pipeline_query_service_pb2_grpc.PipelineQueryServiceStub(channel)
    got = await upstream.BrowsePipelines(
        pipelines_v1_pipeline_query_service_pb2.BrowsePipelinesRequest(order_by="nightly-relay-pipelines-token"),
        timeout=5,
    )
    record = RelayPipelinesTokenRecord(
        next_page_token=normalize(got.page_info.next_page_token),
        correlation_id=normalize(got.result.correlation_id),
        message=normalize(got.result.message),
    )
    sinks: list[RelayPipelinesTokenSink] = [
        RelayPipelinesTokenDatasetWorkflow(channel),
        RelayPipelinesTokenWorkspaceWorkflow(channel),
        RelayPipelinesTokenNotebookQuery(channel),
    ]
    await sinks[0].forward(record)
