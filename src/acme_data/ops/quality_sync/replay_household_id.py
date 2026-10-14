"""Replay household id: reads acme.customers.v1.HouseholdApprovalService/ApproveHousehold and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import household_approval_service_pb2 as customers_v1_household_approval_service_pb2
from acme.customers.v1 import household_approval_service_pb2_grpc as customers_v1_household_approval_service_pb2_grpc
from acme.secrets.v1 import secret_query_service_pb2 as secrets_v1_secret_query_service_pb2
from acme.secrets.v1 import secret_query_service_pb2_grpc as secrets_v1_secret_query_service_pb2_grpc
from acme.venues.v1 import venue_service_pb2 as venues_v1_venue_service_pb2
from acme.venues.v1 import venue_service_pb2_grpc as venues_v1_venue_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReplayHouseholdIdRecord:
    """What replay_household_id keeps of each ApproveHousehold response."""

    parent_id: str
    correlation_id: str
    reference_id: str


class ReplayHouseholdIdWriter(Protocol):
    """Where replay_household_id hands each record."""

    async def push(self, record: ReplayHouseholdIdRecord) -> None: ...


class ReplayHouseholdIdVenue:
    """Passes records to acme.venues.v1.VenueService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = venues_v1_venue_service_pb2_grpc.VenueServiceStub(channel)

    async def push(self, record: ReplayHouseholdIdRecord) -> None:
        await self.stub.GetVenue(venues_v1_venue_service_pb2.GetVenueRequest(venue_id=record.reference_id), timeout=5)


class ReplayHouseholdIdSecretQuery:
    """Sends records to acme.secrets.v1.SecretQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = secrets_v1_secret_query_service_pb2_grpc.SecretQueryServiceStub(channel)

    async def push(self, record: ReplayHouseholdIdRecord) -> None:
        await self.stub.BrowseSecrets(
            secrets_v1_secret_query_service_pb2.BrowseSecretsRequest(
                filter=secrets_v1_secret_query_service_pb2.BrowseSecretsRequest.Filter(owner_id=record.correlation_id),
                order_by=record.reference_id,
            ),
            timeout=5,
        )


class ReplayHouseholdIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: ReplayHouseholdIdRecord) -> None:
        log.info("no sink for record %s", record.parent_id)


async def replay_household_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.HouseholdApprovalService/ApproveHousehold and hands what it keeps to the sink of its
    kind.
    """
    origin = customers_v1_household_approval_service_pb2_grpc.HouseholdApprovalServiceStub(channel)
    reply = await origin.ApproveHousehold(
        customers_v1_household_approval_service_pb2.ApproveHouseholdRequest(reason="live-replay-household-id"),
        timeout=5,
    )
    record = ReplayHouseholdIdRecord(
        parent_id=reply.household.parent_id,
        correlation_id=normalize(reply.result.correlation_id),
        reference_id=reply.outcome.reference_id,
    )
    await deliver_replay_household_id(channel, "secret-query", record)


async def deliver_replay_household_id(channel: grpc.aio.Channel, kind: str, record: ReplayHouseholdIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: ReplayHouseholdIdWriter
    match kind:
        case "venue":
            sink = ReplayHouseholdIdVenue(channel)
        case "secret-query":
            sink = ReplayHouseholdIdSecretQuery(channel)
        case _:
            sink = ReplayHouseholdIdLogOnly()
    await sink.push(record)
