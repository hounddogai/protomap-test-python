"""Route preferences id: reads acme.customers.v1.PreferenceSyncService/SyncPreferences and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import preference_sync_service_pb2 as customers_v1_preference_sync_service_pb2
from acme.customers.v1 import preference_sync_service_pb2_grpc as customers_v1_preference_sync_service_pb2_grpc
from acme.ledger.v1 import ledger_account_service_pb2 as ledger_v1_ledger_account_service_pb2
from acme.ledger.v1 import ledger_account_service_pb2_grpc as ledger_v1_ledger_account_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2 as modelregistry_v1_registered_model_sync_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2_grpc as modelregistry_v1_registered_model_sync_service_pb2_grpc,
)
from acme.shows.v1 import show_query_service_pb2 as shows_v1_show_query_service_pb2
from acme.shows.v1 import show_query_service_pb2_grpc as shows_v1_show_query_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RoutePreferencesIdRecord:
    """What route_preferences_id keeps of each SyncPreferences response."""

    reference_id: str
    status: str


class RoutePreferencesIdDestination(Protocol):
    """Where route_preferences_id hands each record."""

    async def send(self, record: RoutePreferencesIdRecord) -> None: ...


class RoutePreferencesIdLedgerAccount:
    """Sends records to acme.ledger.v1.LedgerAccountService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ledger_v1_ledger_account_service_pb2_grpc.LedgerAccountServiceStub(channel)

    async def send(self, record: RoutePreferencesIdRecord) -> None:
        await self.stub.GetLedgerAccount(
            ledger_v1_ledger_account_service_pb2.GetLedgerAccountRequest(
                ledger_account_id=record.status,
            ),
            timeout=5,
        )


class RoutePreferencesIdShowQuery:
    """Passes records to acme.shows.v1.ShowQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shows_v1_show_query_service_pb2_grpc.ShowQueryServiceStub(channel)

    async def send(self, record: RoutePreferencesIdRecord) -> None:
        await self.stub.FindShows(
            shows_v1_show_query_service_pb2.FindShowsRequest(
                filter=shows_v1_show_query_service_pb2.FindShowsRequest.Filter(owner_id=record.status),
            ),
            timeout=5,
        )


class RoutePreferencesIdRegisteredModelSync:
    """Passes records to acme.modelregistry.v1.RegisteredModelSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_sync_service_pb2_grpc.RegisteredModelSyncServiceStub(channel)

    async def send(self, record: RoutePreferencesIdRecord) -> None:
        await self.stub.PullRegisteredModels(
            modelregistry_v1_registered_model_sync_service_pb2.PullRegisteredModelsRequest(
                details=modelregistry_v1_registered_model_sync_service_pb2.PullRegisteredModelsRequest.Details(
                    peer_region=record.status,
                ),
            ),
            timeout=5,
        )


class RoutePreferencesIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: RoutePreferencesIdRecord) -> None:
        log.info("no sink for record %s", record.reference_id)


async def route_preferences_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.PreferenceSyncService/SyncPreferences and hands what it keeps to the sink of its kind."""
    source = customers_v1_preference_sync_service_pb2_grpc.PreferenceSyncServiceStub(channel)
    reply = await source.SyncPreferences(
        customers_v1_preference_sync_service_pb2.SyncPreferencesRequest(reason="current-route-preferences-id"),
        timeout=5,
    )
    record = RoutePreferencesIdRecord(
        reference_id=reply.outcome.reference_id,
        status=normalize(reply.outcome.status),
    )
    await deliver_route_preferences_id(channel, "ledger-account", record)


async def deliver_route_preferences_id(channel: grpc.aio.Channel, kind: str, record: RoutePreferencesIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: RoutePreferencesIdDestination = RoutePreferencesIdLogOnly()
    if kind == "ledger-account":
        sink = RoutePreferencesIdLedgerAccount(channel)
    elif kind == "show-query":
        sink = RoutePreferencesIdShowQuery(channel)
    elif kind == "registered-model-sync":
        sink = RoutePreferencesIdRegisteredModelSync(channel)
    await sink.send(record)
