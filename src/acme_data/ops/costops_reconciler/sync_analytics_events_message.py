"""Sync analytics events message: reads acme.analytics.v1.AnalyticsEventQueryService/BrowseAnalyticsEvents and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_query_service_pb2 as analytics_v1_analytics_event_query_service_pb2
from acme.analytics.v1 import (
    analytics_event_query_service_pb2_grpc as analytics_v1_analytics_event_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.keymanagement.v1 import crypto_key_service_pb2 as keymanagement_v1_crypto_key_service_pb2
from acme.keymanagement.v1 import crypto_key_service_pb2_grpc as keymanagement_v1_crypto_key_service_pb2_grpc
from acme.keymanagement.v1 import keymanagement_pb2 as keymanagement_v1_keymanagement_pb2
from acme.learning.v1 import course_query_service_pb2 as learning_v1_course_query_service_pb2
from acme.learning.v1 import course_query_service_pb2_grpc as learning_v1_course_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncAnalyticsEventsMessageRecord:
    """What sync_analytics_events_message keeps of each BrowseAnalyticsEvents response."""

    message: str
    correlation_id: str
    next_page_token: str


class SyncAnalyticsEventsMessageDestination(Protocol):
    """Where sync_analytics_events_message hands each record."""

    async def deliver(self, record: SyncAnalyticsEventsMessageRecord) -> None: ...


class SyncAnalyticsEventsMessageCourseQuery:
    """Writes records to acme.learning.v1.CourseQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = learning_v1_course_query_service_pb2_grpc.CourseQueryServiceStub(channel)

    async def deliver(self, record: SyncAnalyticsEventsMessageRecord) -> None:
        await self.stub.CountCourses(
            learning_v1_course_query_service_pb2.CountCoursesRequest(
                filter=learning_v1_course_query_service_pb2.CountCoursesRequest.Filter(query=record.correlation_id),
                page=common_v1_paging_pb2.PageRequest(page_token=record.next_page_token),
            ),
            timeout=5,
        )


class SyncAnalyticsEventsMessageCryptoKey:
    """Writes records to acme.keymanagement.v1.CryptoKeyService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = keymanagement_v1_crypto_key_service_pb2_grpc.CryptoKeyServiceStub(channel)

    @retry_transient
    async def deliver(self, record: SyncAnalyticsEventsMessageRecord) -> None:
        await self.stub.CreateCryptoKey(
            keymanagement_v1_crypto_key_service_pb2.CreateCryptoKeyRequest(
                crypto_key=keymanagement_v1_keymanagement_pb2.CryptoKey(currency_code=record.message),
            ),
            timeout=5,
        )


async def sync_analytics_events_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.AnalyticsEventQueryService/BrowseAnalyticsEvents and hands what it keeps to the sink
    of its kind.
    """
    upstream = analytics_v1_analytics_event_query_service_pb2_grpc.AnalyticsEventQueryServiceStub(channel)
    got = await upstream.BrowseAnalyticsEvents(
        analytics_v1_analytics_event_query_service_pb2.BrowseAnalyticsEventsRequest(order_by="live-sync-analytics-events-message"),
        timeout=5,
    )
    row = SyncAnalyticsEventsMessageRecord(
        message=got.result.message,
        correlation_id=normalize(got.result.correlation_id),
        next_page_token=normalize(got.page_info.next_page_token),
    )
    await act_on_sync_analytics_events_message(channel, "crypto-key", row)


async def act_on_sync_analytics_events_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncAnalyticsEventsMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "course-query": lambda: SyncAnalyticsEventsMessageCourseQuery(channel).deliver(record),
        "crypto-key": lambda: SyncAnalyticsEventsMessageCryptoKey(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
