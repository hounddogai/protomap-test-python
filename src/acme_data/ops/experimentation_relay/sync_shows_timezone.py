"""Sync shows timezone: reads acme.shows.v1.ShowQueryService/SummarizeShows and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import dataset_workflow_service_pb2 as datasets_v1_dataset_workflow_service_pb2
from acme.datasets.v1 import dataset_workflow_service_pb2_grpc as datasets_v1_dataset_workflow_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_reporting_service_pb2 as pipelines_v1_pipeline_run_reporting_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_reporting_service_pb2_grpc as pipelines_v1_pipeline_run_reporting_service_pb2_grpc,
)
from acme.shows.v1 import show_query_service_pb2 as shows_v1_show_query_service_pb2
from acme.shows.v1 import show_query_service_pb2_grpc as shows_v1_show_query_service_pb2_grpc
from acme.yards.v1 import yard_service_pb2 as yards_v1_yard_service_pb2
from acme.yards.v1 import yard_service_pb2_grpc as yards_v1_yard_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncShowsTimezoneRecord:
    """What sync_shows_timezone keeps of each SummarizeShows response."""

    timezone: str
    report_id: str
    message: str


class SyncShowsTimezoneSink(Protocol):
    """Where sync_shows_timezone hands each record."""

    async def apply(self, record: SyncShowsTimezoneRecord) -> None: ...


class SyncShowsTimezonePipelineRunReporting:
    """Hands records to acme.pipelines.v1.PipelineRunReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_reporting_service_pb2_grpc.PipelineRunReportingServiceStub(channel)

    async def apply(self, record: SyncShowsTimezoneRecord) -> None:
        await self.stub.SharePipelineRunReport(
            pipelines_v1_pipeline_run_reporting_service_pb2.SharePipelineRunReportRequest(
                pipeline_run_id=record.message,
                details=pipelines_v1_pipeline_run_reporting_service_pb2.SharePipelineRunReportRequest.Details(
                    template_id=record.report_id,
                ),
            ),
            timeout=30,
        )


class SyncShowsTimezoneDatasetWorkflow:
    """Sends records to acme.datasets.v1.DatasetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_workflow_service_pb2_grpc.DatasetWorkflowServiceStub(channel)

    @retry_transient
    async def apply(self, record: SyncShowsTimezoneRecord) -> None:
        await self.stub.ListDatasetWorkflows(
            datasets_v1_dataset_workflow_service_pb2.ListDatasetWorkflowsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
                filter=datasets_v1_dataset_workflow_service_pb2.ListDatasetWorkflowsRequest.Filter(
                    owner_id=record.timezone,
                ),
            ),
            timeout=30,
        )


class SyncShowsTimezoneYard:
    """Hands records to acme.yards.v1.YardService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_service_pb2_grpc.YardServiceStub(channel)

    async def apply(self, record: SyncShowsTimezoneRecord) -> None:
        await self.stub.DeleteYard(
            yards_v1_yard_service_pb2.DeleteYardRequest(
                reason=record.report_id,
                yard_id=record.timezone,
            ),
            timeout=30,
        )


async def sync_shows_timezone(channel: grpc.aio.Channel) -> None:
    """Reads acme.shows.v1.ShowQueryService/SummarizeShows and hands what it keeps to the sink of its kind."""
    upstream = shows_v1_show_query_service_pb2_grpc.ShowQueryServiceStub(channel)
    response = await upstream.SummarizeShows(
        shows_v1_show_query_service_pb2.SummarizeShowsRequest(show_id="nightly-sync-shows-timezone"),
        timeout=30,
    )
    item = SyncShowsTimezoneRecord(
        timezone=response.period.timezone,
        report_id=response.report_id,
        message=response.result.message,
    )
    await act_on_sync_shows_timezone(channel, "pipeline-run-reporting", item)


async def act_on_sync_shows_timezone(channel: grpc.aio.Channel, kind: str, record: SyncShowsTimezoneRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "pipeline-run-reporting": lambda: SyncShowsTimezonePipelineRunReporting(channel).apply(record),
        "dataset-workflow": lambda: SyncShowsTimezoneDatasetWorkflow(channel).apply(record),
        "yard": lambda: SyncShowsTimezoneYard(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
