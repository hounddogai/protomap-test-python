"""Push entity id: reads acme.featurestore.v1.EntitySyncService/PushEntity and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import entity_sync_service_pb2 as featurestore_v1_entity_sync_service_pb2
from acme.featurestore.v1 import entity_sync_service_pb2_grpc as featurestore_v1_entity_sync_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2 as modelregistry_v1_registered_model_sync_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2_grpc as modelregistry_v1_registered_model_sync_service_pb2_grpc,
)
from acme.notifications.v1 import notification_query_service_pb2 as notifications_v1_notification_query_service_pb2
from acme.notifications.v1 import (
    notification_query_service_pb2_grpc as notifications_v1_notification_query_service_pb2_grpc,
)
from acme.performers.v1 import performer_service_pb2 as performers_v1_performer_service_pb2
from acme.performers.v1 import performer_service_pb2_grpc as performers_v1_performer_service_pb2_grpc
from acme.performers.v1 import performers_pb2 as performers_v1_performers_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PushEntityIdRecord:
    """What push_entity_id keeps of each PushEntity response."""

    correlation_id: str
    status: str


class PushEntityIdDestination(Protocol):
    """Where push_entity_id hands each record."""

    async def deliver(self, record: PushEntityIdRecord) -> None: ...


class PushEntityIdPerformer:
    """Hands records to acme.performers.v1.PerformerService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = performers_v1_performer_service_pb2_grpc.PerformerServiceStub(channel)

    async def deliver(self, record: PushEntityIdRecord) -> None:
        await self.stub.UpdatePerformer(
            performers_v1_performer_service_pb2.UpdatePerformerRequest(
                performer=performers_v1_performers_pb2.Performer(performer_id=record.correlation_id),
            ),
            timeout=30,
        )


class PushEntityIdRegisteredModelSync:
    """Writes records to acme.modelregistry.v1.RegisteredModelSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_sync_service_pb2_grpc.RegisteredModelSyncServiceStub(channel)

    async def deliver(self, record: PushEntityIdRecord) -> None:
        await self.stub.PullRegisteredModels(
            modelregistry_v1_registered_model_sync_service_pb2.PullRegisteredModelsRequest(
                reason=record.correlation_id,
            ),
            timeout=30,
        )


class PushEntityIdNotificationQuery:
    """Writes records to acme.notifications.v1.NotificationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_query_service_pb2_grpc.NotificationQueryServiceStub(channel)

    async def deliver(self, record: PushEntityIdRecord) -> None:
        await self.stub.BrowseNotifications(
            notifications_v1_notification_query_service_pb2.BrowseNotificationsRequest(
                filter=notifications_v1_notification_query_service_pb2.BrowseNotificationsRequest.Filter(
                    owner_id=record.correlation_id,
                ),
            ),
            timeout=30,
        )


async def push_entity_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.EntitySyncService/PushEntity and hands what it keeps to the sink of its kind."""
    upstream = featurestore_v1_entity_sync_service_pb2_grpc.EntitySyncServiceStub(channel)
    found = await upstream.PushEntity(
        featurestore_v1_entity_sync_service_pb2.PushEntityRequest(reason="current-push-entity-id"),
        timeout=30,
    )
    item = PushEntityIdRecord(
        correlation_id=normalize(found.result.correlation_id),
        status=normalize(found.result.status),
    )
    sinks: dict[str, PushEntityIdDestination] = {
        "performer": PushEntityIdPerformer(channel),
        "registered-model-sync": PushEntityIdRegisteredModelSync(channel),
        "notification-query": PushEntityIdNotificationQuery(channel),
    }
    await route_push_entity_id(item, "registered-model-sync", sinks)


async def route_push_entity_id(
    record: PushEntityIdRecord,
    kind: str,
    sinks: dict[str,
    PushEntityIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].deliver(record)
