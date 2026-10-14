"""Sync search index id: reads acme.search.v1.SearchIndexValidationService/ScoreSearchIndex and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2 as forecasting_v1_demand_forecast_validation_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2_grpc as forecasting_v1_demand_forecast_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.identity.v1 import identity_pb2 as identity_v1_identity_pb2
from acme.identity.v1 import user_validation_service_pb2 as identity_v1_user_validation_service_pb2
from acme.identity.v1 import user_validation_service_pb2_grpc as identity_v1_user_validation_service_pb2_grpc
from acme.notifications.v1 import (
    notification_validation_service_pb2 as notifications_v1_notification_validation_service_pb2,
)
from acme.notifications.v1 import (
    notification_validation_service_pb2_grpc as notifications_v1_notification_validation_service_pb2_grpc,
)
from acme.notifications.v1 import notifications_pb2 as notifications_v1_notifications_pb2
from acme.search.v1 import search_index_validation_service_pb2 as search_v1_search_index_validation_service_pb2
from acme.search.v1 import (
    search_index_validation_service_pb2_grpc as search_v1_search_index_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncSearchIndexIdRecord:
    """What sync_search_index_id keeps of each ScoreSearchIndex response."""

    search_index_id: str
    correlation_id: str
    status: str


class SyncSearchIndexIdDestination(Protocol):
    """Where sync_search_index_id hands each record."""

    async def deliver(self, record: SyncSearchIndexIdRecord) -> None: ...


class SyncSearchIndexIdDemandForecastValidation:
    """Sends records to acme.forecasting.v1.DemandForecastValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_validation_service_pb2_grpc.DemandForecastValidationServiceStub(
            channel,
        )

    async def deliver(self, record: SyncSearchIndexIdRecord) -> None:
        await self.stub.ExplainDemandForecastDecision(
            forecasting_v1_demand_forecast_validation_service_pb2.ExplainDemandForecastDecisionRequest(
                reason=record.status,
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(
                    number=record.correlation_id,
                    demand_forecast_id=record.search_index_id,
                ),
            ),
            timeout=30,
        )


class SyncSearchIndexIdNotificationValidation:
    """Sends records to acme.notifications.v1.NotificationValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_validation_service_pb2_grpc.NotificationValidationServiceStub(channel)

    async def deliver(self, record: SyncSearchIndexIdRecord) -> None:
        await self.stub.ScoreNotification(
            notifications_v1_notification_validation_service_pb2.ScoreNotificationRequest(
                notification=notifications_v1_notifications_pb2.Notification(subject=record.correlation_id),
            ),
            timeout=30,
        )


class SyncSearchIndexIdUserValidation:
    """Hands records to acme.identity.v1.UserValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = identity_v1_user_validation_service_pb2_grpc.UserValidationServiceStub(channel)

    async def deliver(self, record: SyncSearchIndexIdRecord) -> None:
        await self.stub.CheckUserEligibility(
            identity_v1_user_validation_service_pb2.CheckUserEligibilityRequest(
                details=identity_v1_user_validation_service_pb2.CheckUserEligibilityRequest.Details(
                    locale=record.search_index_id,
                ),
                reason=record.status,
                user=identity_v1_identity_pb2.User(user_id=record.correlation_id),
            ),
            timeout=30,
        )


class SyncSearchIndexIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: SyncSearchIndexIdRecord) -> None:
        log.info("no sink for record %s", record.search_index_id)


async def sync_search_index_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.search.v1.SearchIndexValidationService/ScoreSearchIndex and hands what it keeps to the sink of its
    kind.
    """
    source = search_v1_search_index_validation_service_pb2_grpc.SearchIndexValidationServiceStub(channel)
    found = await source.ScoreSearchIndex(
        search_v1_search_index_validation_service_pb2.ScoreSearchIndexRequest(search_index_id="current-sync-search-index-id"),
        timeout=30,
    )
    record = SyncSearchIndexIdRecord(
        search_index_id=normalize(found.search_index.search_index_id),
        correlation_id=normalize(found.result.correlation_id),
        status=found.result.status,
    )
    await deliver_sync_search_index_id(channel, "demand-forecast-validation", record)


async def deliver_sync_search_index_id(channel: grpc.aio.Channel, kind: str, record: SyncSearchIndexIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: SyncSearchIndexIdDestination
    match kind:
        case "demand-forecast-validation":
            sink = SyncSearchIndexIdDemandForecastValidation(channel)
        case "notification-validation":
            sink = SyncSearchIndexIdNotificationValidation(channel)
        case "user-validation":
            sink = SyncSearchIndexIdUserValidation(channel)
        case _:
            sink = SyncSearchIndexIdLogOnly()
    await sink.deliver(record)
