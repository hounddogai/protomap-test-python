"""Replay dataset versions status: reads acme.datasets.v1.DatasetVersionQueryService/FindDatasetVersions and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.concessions.v1 import concession_stand_query_service_pb2 as concessions_v1_concession_stand_query_service_pb2
from acme.concessions.v1 import (
    concession_stand_query_service_pb2_grpc as concessions_v1_concession_stand_query_service_pb2_grpc,
)
from acme.datasets.v1 import dataset_approval_service_pb2 as datasets_v1_dataset_approval_service_pb2
from acme.datasets.v1 import dataset_approval_service_pb2_grpc as datasets_v1_dataset_approval_service_pb2_grpc
from acme.datasets.v1 import dataset_version_query_service_pb2 as datasets_v1_dataset_version_query_service_pb2
from acme.datasets.v1 import (
    dataset_version_query_service_pb2_grpc as datasets_v1_dataset_version_query_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2 as recommendations_v1_interaction_lifecycle_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2_grpc as recommendations_v1_interaction_lifecycle_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReplayDatasetVersionsStatusRecord:
    """What replay_dataset_versions_status keeps of each FindDatasetVersions response."""

    status: str
    next_page_token: str
    correlation_id: str


class ReplayDatasetVersionsStatusDestination(Protocol):
    """Where replay_dataset_versions_status hands each record."""

    async def deliver(self, record: ReplayDatasetVersionsStatusRecord) -> None: ...


class ReplayDatasetVersionsStatusInteractionLifecycle:
    """Sends records to acme.recommendations.v1.InteractionLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_lifecycle_service_pb2_grpc.InteractionLifecycleServiceStub(channel)

    async def deliver(self, record: ReplayDatasetVersionsStatusRecord) -> None:
        await self.stub.ScheduleInteractionExpiry(
            recommendations_v1_interaction_lifecycle_service_pb2.ScheduleInteractionExpiryRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(correlation_id=record.correlation_id),
            ),
            timeout=30,
        )


class ReplayDatasetVersionsStatusConcessionStandQuery:
    """Passes records to acme.concessions.v1.ConcessionStandQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = concessions_v1_concession_stand_query_service_pb2_grpc.ConcessionStandQueryServiceStub(channel)

    async def deliver(self, record: ReplayDatasetVersionsStatusRecord) -> None:
        await self.stub.SuggestConcessionStands(
            concessions_v1_concession_stand_query_service_pb2.SuggestConcessionStandsRequest(
                order_by=record.next_page_token,
                filter=concessions_v1_concession_stand_query_service_pb2.SuggestConcessionStandsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=30,
        )


class ReplayDatasetVersionsStatusDatasetApproval:
    """Writes records to acme.datasets.v1.DatasetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_approval_service_pb2_grpc.DatasetApprovalServiceStub(channel)

    async def deliver(self, record: ReplayDatasetVersionsStatusRecord) -> None:
        await self.stub.GetDatasetApprovalStatus(
            datasets_v1_dataset_approval_service_pb2.GetDatasetApprovalStatusRequest(
                dataset_id=record.status,
            ),
            timeout=30,
        )


class ReplayDatasetVersionsStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: ReplayDatasetVersionsStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def replay_dataset_versions_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetVersionQueryService/FindDatasetVersions and hands what it keeps to the sink of
    its kind.
    """
    upstream = datasets_v1_dataset_version_query_service_pb2_grpc.DatasetVersionQueryServiceStub(channel)
    got = await upstream.FindDatasetVersions(
        datasets_v1_dataset_version_query_service_pb2.FindDatasetVersionsRequest(order_by="default-replay-dataset-versions-status"),
        timeout=30,
    )
    item = ReplayDatasetVersionsStatusRecord(
        status=got.result.status,
        next_page_token=got.page_info.next_page_token,
        correlation_id=got.result.correlation_id,
    )
    await deliver_replay_dataset_versions_status(channel, "interaction-lifecycle", item)


async def deliver_replay_dataset_versions_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayDatasetVersionsStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ReplayDatasetVersionsStatusDestination
    match kind:
        case "interaction-lifecycle":
            sink = ReplayDatasetVersionsStatusInteractionLifecycle(channel)
        case "concession-stand-query":
            sink = ReplayDatasetVersionsStatusConcessionStandQuery(channel)
        case "dataset-approval":
            sink = ReplayDatasetVersionsStatusDatasetApproval(channel)
        case _:
            sink = ReplayDatasetVersionsStatusLogOnly()
    await sink.deliver(record)
