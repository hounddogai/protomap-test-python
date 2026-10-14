"""Replay label set expiry status: reads acme.labeling.v1.LabelSetLifecycleService/ScheduleLabelSetExpiry and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_version_approval_service_pb2 as datasets_v1_dataset_version_approval_service_pb2
from acme.datasets.v1 import (
    dataset_version_approval_service_pb2_grpc as datasets_v1_dataset_version_approval_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_lifecycle_service_pb2 as labeling_v1_label_set_lifecycle_service_pb2
from acme.labeling.v1 import label_set_lifecycle_service_pb2_grpc as labeling_v1_label_set_lifecycle_service_pb2_grpc
from acme.search.v1 import search_index_query_service_pb2 as search_v1_search_index_query_service_pb2
from acme.search.v1 import search_index_query_service_pb2_grpc as search_v1_search_index_query_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReplayLabelSetExpiryStatusRecord:
    """What replay_label_set_expiry_status keeps of each ScheduleLabelSetExpiry response."""

    status: str
    message: str


class ReplayLabelSetExpiryStatusSink(Protocol):
    """Where replay_label_set_expiry_status hands each record."""

    async def write(self, record: ReplayLabelSetExpiryStatusRecord) -> None: ...


class ReplayLabelSetExpiryStatusDatasetVersionApproval:
    """Sends records to acme.datasets.v1.DatasetVersionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_approval_service_pb2_grpc.DatasetVersionApprovalServiceStub(channel)

    async def write(self, record: ReplayLabelSetExpiryStatusRecord) -> None:
        await self.stub.GetDatasetVersionApprovalStatus(
            datasets_v1_dataset_version_approval_service_pb2.GetDatasetVersionApprovalStatusRequest(
                dataset_version_id=record.status,
            ),
            timeout=10,
        )


class ReplayLabelSetExpiryStatusSearchIndexQuery:
    """Hands records to acme.search.v1.SearchIndexQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = search_v1_search_index_query_service_pb2_grpc.SearchIndexQueryServiceStub(channel)

    async def write(self, record: ReplayLabelSetExpiryStatusRecord) -> None:
        await self.stub.FindSearchIndexes(
            search_v1_search_index_query_service_pb2.FindSearchIndexesRequest(
                filter=search_v1_search_index_query_service_pb2.FindSearchIndexesRequest.Filter(
                    query=record.status,
                    owner_id=record.message,
                ),
            ),
            timeout=10,
        )


class ReplayLabelSetExpiryStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: ReplayLabelSetExpiryStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def replay_label_set_expiry_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelSetLifecycleService/ScheduleLabelSetExpiry and hands what it keeps to the sink of
    its kind.
    """
    upstream = labeling_v1_label_set_lifecycle_service_pb2_grpc.LabelSetLifecycleServiceStub(channel)
    reply = await upstream.ScheduleLabelSetExpiry(
        labeling_v1_label_set_lifecycle_service_pb2.ScheduleLabelSetExpiryRequest(reason="live-replay-label-set-expiry-status"),
        timeout=10,
    )
    item = ReplayLabelSetExpiryStatusRecord(
        status=reply.outcome.status,
        message=reply.result.message,
    )
    await deliver_replay_label_set_expiry_status(channel, "search-index-query", item)


async def deliver_replay_label_set_expiry_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayLabelSetExpiryStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ReplayLabelSetExpiryStatusSink
    match kind:
        case "dataset-version-approval":
            sink = ReplayLabelSetExpiryStatusDatasetVersionApproval(channel)
        case "search-index-query":
            sink = ReplayLabelSetExpiryStatusSearchIndexQuery(channel)
        case _:
            sink = ReplayLabelSetExpiryStatusLogOnly()
    await sink.write(record)
