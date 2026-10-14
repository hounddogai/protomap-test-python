"""Hand off workspace source message: reads acme.datahub.v1.WorkspaceIntegrationService/ConnectWorkspaceSource and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import workspace_integration_service_pb2 as datahub_v1_workspace_integration_service_pb2
from acme.datahub.v1 import workspace_integration_service_pb2_grpc as datahub_v1_workspace_integration_service_pb2_grpc
from acme.datasets.v1 import dataset_version_query_service_pb2 as datasets_v1_dataset_version_query_service_pb2
from acme.datasets.v1 import (
    dataset_version_query_service_pb2_grpc as datasets_v1_dataset_version_query_service_pb2_grpc,
)
from acme.metrics.v1 import metric_series_query_service_pb2 as metrics_v1_metric_series_query_service_pb2
from acme.metrics.v1 import metric_series_query_service_pb2_grpc as metrics_v1_metric_series_query_service_pb2_grpc
from acme.search.v1 import search_index_service_pb2 as search_v1_search_index_service_pb2
from acme.search.v1 import search_index_service_pb2_grpc as search_v1_search_index_service_pb2_grpc
from acme.search.v1 import search_pb2 as search_v1_search_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffWorkspaceSourceMessageRecord:
    """What hand_off_workspace_source_message keeps of each ConnectWorkspaceSource response."""

    message: str
    workspace_id: str
    status: str


class HandOffWorkspaceSourceMessageTarget(Protocol):
    """Where hand_off_workspace_source_message hands each record."""

    async def write(self, record: HandOffWorkspaceSourceMessageRecord) -> None: ...


class HandOffWorkspaceSourceMessageSearchIndex:
    """Writes records to acme.search.v1.SearchIndexService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = search_v1_search_index_service_pb2_grpc.SearchIndexServiceStub(channel)

    async def write(self, record: HandOffWorkspaceSourceMessageRecord) -> None:
        await self.stub.UpdateSearchIndex(
            search_v1_search_index_service_pb2.UpdateSearchIndexRequest(
                search_index=search_v1_search_pb2.SearchIndex(search_index_id=record.workspace_id, name=record.message),
            ),
            timeout=15,
        )


class HandOffWorkspaceSourceMessageDatasetVersionQuery:
    """Sends records to acme.datasets.v1.DatasetVersionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_query_service_pb2_grpc.DatasetVersionQueryServiceStub(channel)

    async def write(self, record: HandOffWorkspaceSourceMessageRecord) -> None:
        await self.stub.SummarizeDatasetVersions(
            datasets_v1_dataset_version_query_service_pb2.SummarizeDatasetVersionsRequest(
                reason=record.message,
                dataset_version_id=record.status,
            ),
            timeout=15,
        )


class HandOffWorkspaceSourceMessageMetricSeriesQuery:
    """Writes records to acme.metrics.v1.MetricSeriesQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_query_service_pb2_grpc.MetricSeriesQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: HandOffWorkspaceSourceMessageRecord) -> None:
        await self.stub.CountMetricSerieses(
            metrics_v1_metric_series_query_service_pb2.CountMetricSeriesesRequest(
                filter=metrics_v1_metric_series_query_service_pb2.CountMetricSeriesesRequest.Filter(
                    owner_id=record.status,
                    region=record.message,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.workspace_id),
            ),
            timeout=15,
        )


async def hand_off_workspace_source_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.WorkspaceIntegrationService/ConnectWorkspaceSource and hands what it keeps to the sink
    of its kind.
    """
    upstream = datahub_v1_workspace_integration_service_pb2_grpc.WorkspaceIntegrationServiceStub(channel)
    got = await upstream.ConnectWorkspaceSource(
        datahub_v1_workspace_integration_service_pb2.ConnectWorkspaceSourceRequest(workspace_id="live-hand-off-workspace-source-message"),
        timeout=15,
    )
    item = HandOffWorkspaceSourceMessageRecord(
        message=got.result.message,
        workspace_id=normalize(got.workspace.workspace_id),
        status=got.outcome.status,
    )
    sinks: dict[str, HandOffWorkspaceSourceMessageTarget] = {
        "search-index": HandOffWorkspaceSourceMessageSearchIndex(channel),
        "dataset-version-query": HandOffWorkspaceSourceMessageDatasetVersionQuery(channel),
        "metric-series-query": HandOffWorkspaceSourceMessageMetricSeriesQuery(channel),
    }
    sink = sinks.get(os.environ.get("HAND_OFF_WORKSPACE_SOURCE_MESSAGE_TARGET", ""))
    if sink is None:
        return
    await sink.write(item)
