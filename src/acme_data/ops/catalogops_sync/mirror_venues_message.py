"""Mirror venues message: reads acme.venues.v1.VenueService/SearchVenues and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2 as datasets_v1_dataset_version_calculation_service_pb2,
)
from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2_grpc as datasets_v1_dataset_version_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import entity_lifecycle_service_pb2 as featurestore_v1_entity_lifecycle_service_pb2
from acme.featurestore.v1 import entity_lifecycle_service_pb2_grpc as featurestore_v1_entity_lifecycle_service_pb2_grpc
from acme.ratelimiting.v1 import rate_limit_service_pb2 as ratelimiting_v1_rate_limit_service_pb2
from acme.ratelimiting.v1 import rate_limit_service_pb2_grpc as ratelimiting_v1_rate_limit_service_pb2_grpc
from acme.ratelimiting.v1 import ratelimiting_pb2 as ratelimiting_v1_ratelimiting_pb2
from acme.venues.v1 import venue_service_pb2 as venues_v1_venue_service_pb2
from acme.venues.v1 import venue_service_pb2_grpc as venues_v1_venue_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorVenuesMessageRecord:
    """What mirror_venues_message keeps of each SearchVenues response."""

    message: str
    correlation_id: str
    next_page_token: str
    status: str


class MirrorVenuesMessageDestination(Protocol):
    """Where mirror_venues_message hands each record."""

    async def write(self, record: MirrorVenuesMessageRecord) -> None: ...


class MirrorVenuesMessageEntityLifecycle:
    """Passes records to acme.featurestore.v1.EntityLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_lifecycle_service_pb2_grpc.EntityLifecycleServiceStub(channel)

    async def write(self, record: MirrorVenuesMessageRecord) -> None:
        await self.stub.ReinstateEntity(
            featurestore_v1_entity_lifecycle_service_pb2.ReinstateEntityRequest(
                reason=record.status,
            ),
            timeout=30,
        )


class MirrorVenuesMessageRateLimit:
    """Passes records to acme.ratelimiting.v1.RateLimitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_service_pb2_grpc.RateLimitServiceStub(channel)

    async def write(self, record: MirrorVenuesMessageRecord) -> None:
        await self.stub.CloneRateLimit(
            ratelimiting_v1_rate_limit_service_pb2.CloneRateLimitRequest(
                rate_limit=ratelimiting_v1_ratelimiting_pb2.RateLimit(name=record.correlation_id),
            ),
            timeout=30,
        )


class MirrorVenuesMessageDatasetVersionCalculation:
    """Writes records to acme.datasets.v1.DatasetVersionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_calculation_service_pb2_grpc.DatasetVersionCalculationServiceStub(
            channel,
        )

    async def write(self, record: MirrorVenuesMessageRecord) -> None:
        await self.stub.ExplainDatasetVersionCalculation(
            datasets_v1_dataset_version_calculation_service_pb2.ExplainDatasetVersionCalculationRequest(
                dataset_version_id=record.status,
            ),
            timeout=30,
        )


class MirrorVenuesMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: MirrorVenuesMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def mirror_venues_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.venues.v1.VenueService/SearchVenues and hands what it keeps to the sink of its kind."""
    upstream = venues_v1_venue_service_pb2_grpc.VenueServiceStub(channel)
    response = await upstream.SearchVenues(
        venues_v1_venue_service_pb2.SearchVenuesRequest(order_by="current-mirror-venues-message"),
        timeout=30,
    )
    row = MirrorVenuesMessageRecord(
        message=response.result.message,
        correlation_id=normalize(response.result.correlation_id),
        next_page_token=response.page_info.next_page_token,
        status=response.result.status,
    )
    await deliver_mirror_venues_message(channel, "entity-lifecycle", row)


async def deliver_mirror_venues_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorVenuesMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: MirrorVenuesMessageDestination
    match kind:
        case "entity-lifecycle":
            sink = MirrorVenuesMessageEntityLifecycle(channel)
        case "rate-limit":
            sink = MirrorVenuesMessageRateLimit(channel)
        case "dataset-version-calculation":
            sink = MirrorVenuesMessageDatasetVersionCalculation(channel)
        case _:
            sink = MirrorVenuesMessageLogOnly()
    await sink.write(record)
