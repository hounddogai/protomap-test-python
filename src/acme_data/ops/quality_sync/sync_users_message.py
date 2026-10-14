"""Sync users message: reads acme.identity.v1.UserService/ListUsers and hands what it keeps to the sink of its kind."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import entity_import_service_pb2 as featurestore_v1_entity_import_service_pb2
from acme.featurestore.v1 import entity_import_service_pb2_grpc as featurestore_v1_entity_import_service_pb2_grpc
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.identity.v1 import user_service_pb2 as identity_v1_user_service_pb2
from acme.identity.v1 import user_service_pb2_grpc as identity_v1_user_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_validation_service_pb2 as lineage_v1_lineage_edge_validation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_validation_service_pb2_grpc as lineage_v1_lineage_edge_validation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.recommendations.v1 import (
    interaction_approval_service_pb2 as recommendations_v1_interaction_approval_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2_grpc as recommendations_v1_interaction_approval_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncUsersMessageRecord:
    """What sync_users_message keeps of each ListUsers response."""

    message: str
    correlation_id: str


class SyncUsersMessageDestination(Protocol):
    """Where sync_users_message hands each record."""

    async def forward(self, record: SyncUsersMessageRecord) -> None: ...


class SyncUsersMessageLineageEdgeValidation:
    """Sends records to acme.lineage.v1.LineageEdgeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_validation_service_pb2_grpc.LineageEdgeValidationServiceStub(channel)

    async def forward(self, record: SyncUsersMessageRecord) -> None:
        await self.stub.ScoreLineageEdge(
            lineage_v1_lineage_edge_validation_service_pb2.ScoreLineageEdgeRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(lineage_edge_id=record.correlation_id),
            ),
            timeout=5,
        )


class SyncUsersMessageEntityImport:
    """Passes records to acme.featurestore.v1.EntityImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_import_service_pb2_grpc.EntityImportServiceStub(channel)

    @retry_transient
    async def forward(self, record: SyncUsersMessageRecord) -> None:
        await self.stub.MapEntityImportColumns(
            featurestore_v1_entity_import_service_pb2.MapEntityImportColumnsRequest(
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.correlation_id),
                reason=record.message,
            ),
            timeout=5,
        )


class SyncUsersMessageInteractionApproval:
    """Writes records to acme.recommendations.v1.InteractionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_approval_service_pb2_grpc.InteractionApprovalServiceStub(channel)

    async def forward(self, record: SyncUsersMessageRecord) -> None:
        await self.stub.GetInteractionApprovalStatus(
            recommendations_v1_interaction_approval_service_pb2.GetInteractionApprovalStatusRequest(
                interaction_id=record.correlation_id,
            ),
            timeout=5,
        )


class SyncUsersMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: SyncUsersMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def sync_users_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.identity.v1.UserService/ListUsers and hands what it keeps to the sink of its kind."""
    source = identity_v1_user_service_pb2_grpc.UserServiceStub(channel)
    got = await source.ListUsers(
        identity_v1_user_service_pb2.ListUsersRequest(order_by="main-sync-users-message"),
        timeout=5,
    )
    entry = SyncUsersMessageRecord(
        message=got.result.message,
        correlation_id=got.result.correlation_id,
    )
    await dispatch_sync_users_message(channel, "interaction-approval", entry)


async def dispatch_sync_users_message(channel: grpc.aio.Channel, kind: str, record: SyncUsersMessageRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = SyncUsersMessageLogOnly().forward
    if kind == "lineage-edge-validation":
        write = SyncUsersMessageLineageEdgeValidation(channel).forward
    elif kind == "entity-import":
        write = SyncUsersMessageEntityImport(channel).forward
    elif kind == "interaction-approval":
        write = SyncUsersMessageInteractionApproval(channel).forward
    await write(record)
