"""Propagate notifications status: reads acme.notifications.v1.NotificationQueryService/BrowseNotifications and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import customer_query_service_pb2 as customers_v1_customer_query_service_pb2
from acme.customers.v1 import customer_query_service_pb2_grpc as customers_v1_customer_query_service_pb2_grpc
from acme.notifications.v1 import notification_query_service_pb2 as notifications_v1_notification_query_service_pb2
from acme.notifications.v1 import (
    notification_query_service_pb2_grpc as notifications_v1_notification_query_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    recommendation_set_query_service_pb2 as recommendations_v1_recommendation_set_query_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_query_service_pb2_grpc as recommendations_v1_recommendation_set_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PropagateNotificationsStatusRecord:
    """What propagate_notifications_status keeps of each BrowseNotifications response."""

    status: str
    message: str
    correlation_id: str
    next_page_token: str


class PropagateNotificationsStatusTarget(Protocol):
    """Where propagate_notifications_status hands each record."""

    async def push(self, record: PropagateNotificationsStatusRecord) -> None: ...


class PropagateNotificationsStatusCustomerQuery:
    """Passes records to acme.customers.v1.CustomerQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_query_service_pb2_grpc.CustomerQueryServiceStub(channel)

    async def push(self, record: PropagateNotificationsStatusRecord) -> None:
        await self.stub.SuggestCustomers(
            customers_v1_customer_query_service_pb2.SuggestCustomersRequest(
                filter=customers_v1_customer_query_service_pb2.SuggestCustomersRequest.Filter(
                    region=record.correlation_id,
                ),
                order_by=record.status,
            ),
            timeout=30,
        )


class PropagateNotificationsStatusRecommendationSetQuery:
    """Passes records to acme.recommendations.v1.RecommendationSetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_query_service_pb2_grpc.RecommendationSetQueryServiceStub(
            channel,
        )

    async def push(self, record: PropagateNotificationsStatusRecord) -> None:
        await self.stub.FindRecommendationSets(
            recommendations_v1_recommendation_set_query_service_pb2.FindRecommendationSetsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.next_page_token),
                filter=recommendations_v1_recommendation_set_query_service_pb2.FindRecommendationSetsRequest.Filter(
                    owner_id=record.correlation_id,
                ),
            ),
            timeout=30,
        )


async def propagate_notifications_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.notifications.v1.NotificationQueryService/BrowseNotifications and hands what it keeps to the sink
    of its kind.
    """
    upstream = notifications_v1_notification_query_service_pb2_grpc.NotificationQueryServiceStub(channel)
    found = await upstream.BrowseNotifications(
        notifications_v1_notification_query_service_pb2.BrowseNotificationsRequest(order_by="main-propagate-notifications-status"),
        timeout=30,
    )
    row = PropagateNotificationsStatusRecord(
        status=found.result.status,
        message=normalize(found.result.message),
        correlation_id=found.result.correlation_id,
        next_page_token=found.page_info.next_page_token,
    )
    sinks: list[PropagateNotificationsStatusTarget] = [
        PropagateNotificationsStatusCustomerQuery(channel),
        PropagateNotificationsStatusRecommendationSetQuery(channel),
    ]
    await sinks[1].push(row)
