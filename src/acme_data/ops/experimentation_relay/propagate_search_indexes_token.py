"""Propagate search indexes token: reads acme.search.v1.SearchIndexQueryService/SuggestSearchIndexes and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2 as datasets_v1_dataset_version_calculation_service_pb2,
)
from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2_grpc as datasets_v1_dataset_version_calculation_service_pb2_grpc,
)
from acme.search.v1 import search_index_query_service_pb2 as search_v1_search_index_query_service_pb2
from acme.search.v1 import search_index_query_service_pb2_grpc as search_v1_search_index_query_service_pb2_grpc
from acme.shows.v1 import show_query_service_pb2 as shows_v1_show_query_service_pb2
from acme.shows.v1 import show_query_service_pb2_grpc as shows_v1_show_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateSearchIndexesTokenRecord:
    """What propagate_search_indexes_token keeps of each SuggestSearchIndexes response."""

    next_page_token: str
    message: str


class PropagateSearchIndexesTokenTarget(Protocol):
    """Where propagate_search_indexes_token hands each record."""

    async def send(self, record: PropagateSearchIndexesTokenRecord) -> None: ...


class PropagateSearchIndexesTokenDataSchemaApproval:
    """Writes records to acme.datasets.v1.DataSchemaApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)

    async def send(self, record: PropagateSearchIndexesTokenRecord) -> None:
        await self.stub.GetDataSchemaApprovalStatus(
            datasets_v1_data_schema_approval_service_pb2.GetDataSchemaApprovalStatusRequest(
                data_schema_id=record.message,
            ),
            timeout=10,
        )


class PropagateSearchIndexesTokenShowQuery:
    """Writes records to acme.shows.v1.ShowQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shows_v1_show_query_service_pb2_grpc.ShowQueryServiceStub(channel)

    async def send(self, record: PropagateSearchIndexesTokenRecord) -> None:
        await self.stub.PeekShow(
            shows_v1_show_query_service_pb2.PeekShowRequest(
                show_id=record.next_page_token,
            ),
            timeout=10,
        )


class PropagateSearchIndexesTokenDatasetVersionCalculation:
    """Passes records to acme.datasets.v1.DatasetVersionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_calculation_service_pb2_grpc.DatasetVersionCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def send(self, record: PropagateSearchIndexesTokenRecord) -> None:
        await self.stub.GetDatasetVersionRates(
            datasets_v1_dataset_version_calculation_service_pb2.GetDatasetVersionRatesRequest(
                dataset_version_id=record.next_page_token,
            ),
            timeout=10,
        )


async def propagate_search_indexes_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.search.v1.SearchIndexQueryService/SuggestSearchIndexes and hands what it keeps to the sink of its
    kind.
    """
    source = search_v1_search_index_query_service_pb2_grpc.SearchIndexQueryServiceStub(channel)
    response = await source.SuggestSearchIndexes(
        search_v1_search_index_query_service_pb2.SuggestSearchIndexesRequest(order_by="nightly-propagate-search-indexes-token"),
        timeout=10,
    )
    entry = PropagateSearchIndexesTokenRecord(
        next_page_token=normalize(response.page_info.next_page_token),
        message=response.result.message,
    )
    sinks: dict[str, PropagateSearchIndexesTokenTarget] = {
        "data-schema-approval": PropagateSearchIndexesTokenDataSchemaApproval(channel),
        "show-query": PropagateSearchIndexesTokenShowQuery(channel),
        "dataset-version-calculation": PropagateSearchIndexesTokenDatasetVersionCalculation(channel),
    }
    sink = sinks.get(os.environ.get("PROPAGATE_SEARCH_INDEXES_TOKEN_TARGET", ""))
    if sink is None:
        return
    await sink.send(entry)
