"""Sync conversations status: reads acme.messaging.v1.ConversationQueryService/ResolveConversations and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import entity_import_service_pb2 as featurestore_v1_entity_import_service_pb2
from acme.featurestore.v1 import entity_import_service_pb2_grpc as featurestore_v1_entity_import_service_pb2_grpc
from acme.messaging.v1 import conversation_query_service_pb2 as messaging_v1_conversation_query_service_pb2
from acme.messaging.v1 import conversation_query_service_pb2_grpc as messaging_v1_conversation_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_lifecycle_service_pb2 as pipelines_v1_pipeline_step_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2 as recommendations_v1_interaction_lifecycle_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2_grpc as recommendations_v1_interaction_lifecycle_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2
from acme.search.v1 import search_index_service_pb2 as search_v1_search_index_service_pb2
from acme.search.v1 import search_index_service_pb2_grpc as search_v1_search_index_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncConversationsStatusRecord:
    """What sync_conversations_status keeps of each ResolveConversations response."""

    status: str
    next_page_token: str
    correlation_id: str
    message: str


class SyncConversationsStatusDestination(Protocol):
    """Where sync_conversations_status hands each record."""

    async def push(self, record: SyncConversationsStatusRecord) -> None: ...


class SyncConversationsStatusSearchIndex:
    """Passes records to acme.search.v1.SearchIndexService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = search_v1_search_index_service_pb2_grpc.SearchIndexServiceStub(channel)

    async def push(self, record: SyncConversationsStatusRecord) -> None:
        await self.stub.SearchSearchIndexes(
            search_v1_search_index_service_pb2.SearchSearchIndexesRequest(
                filter=search_v1_search_index_service_pb2.SearchSearchIndexesRequest.Filter(
                    query=record.next_page_token,
                    region=record.status,
                ),
                order_by=record.correlation_id,
            ),
            timeout=10,
        )


class SyncConversationsStatusInteractionLifecycle:
    """Writes records to acme.recommendations.v1.InteractionLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_lifecycle_service_pb2_grpc.InteractionLifecycleServiceStub(channel)

    async def push(self, record: SyncConversationsStatusRecord) -> None:
        await self.stub.ScheduleInteractionExpiry(
            recommendations_v1_interaction_lifecycle_service_pb2.ScheduleInteractionExpiryRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(interaction_id=record.next_page_token),
            ),
            timeout=10,
        )


class SyncConversationsStatusPipelineStepLifecycle:
    """Sends records to acme.pipelines.v1.PipelineStepLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc.PipelineStepLifecycleServiceStub(channel)

    async def push(self, record: SyncConversationsStatusRecord) -> None:
        await self.stub.ActivatePipelineStep(
            pipelines_v1_pipeline_step_lifecycle_service_pb2.ActivatePipelineStepRequest(
                reason=record.next_page_token,
            ),
            timeout=10,
        )


class SyncConversationsStatusEntityImport:
    """Writes records to acme.featurestore.v1.EntityImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_import_service_pb2_grpc.EntityImportServiceStub(channel)

    async def push(self, record: SyncConversationsStatusRecord) -> None:
        await self.stub.GetEntityImportStatus(
            featurestore_v1_entity_import_service_pb2.GetEntityImportStatusRequest(
                entity_id=record.next_page_token,
            ),
            timeout=10,
        )


class SyncConversationsStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: SyncConversationsStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def sync_conversations_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.messaging.v1.ConversationQueryService/ResolveConversations and hands what it keeps to the sink of
    its kind.
    """
    origin = messaging_v1_conversation_query_service_pb2_grpc.ConversationQueryServiceStub(channel)
    found = await origin.ResolveConversations(
        messaging_v1_conversation_query_service_pb2.ResolveConversationsRequest(),
        timeout=10,
    )
    entry = SyncConversationsStatusRecord(
        status=found.result.status,
        next_page_token=found.page_info.next_page_token,
        correlation_id=found.result.correlation_id,
        message=found.result.message,
    )
    await deliver_sync_conversations_status(channel, "pipeline-step-lifecycle", entry)


async def deliver_sync_conversations_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncConversationsStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: SyncConversationsStatusDestination
    match kind:
        case "search-index":
            sink = SyncConversationsStatusSearchIndex(channel)
        case "interaction-lifecycle":
            sink = SyncConversationsStatusInteractionLifecycle(channel)
        case "pipeline-step-lifecycle":
            sink = SyncConversationsStatusPipelineStepLifecycle(channel)
        case "entity-import":
            sink = SyncConversationsStatusEntityImport(channel)
        case _:
            sink = SyncConversationsStatusLogOnly()
    await sink.push(record)
