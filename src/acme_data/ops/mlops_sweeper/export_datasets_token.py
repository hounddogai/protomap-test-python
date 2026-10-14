"""Export datasets token: reads acme.datasets.v1.DatasetQueryService/BrowseDatasets and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_query_service_pb2 as datasets_v1_dataset_query_service_pb2
from acme.datasets.v1 import dataset_query_service_pb2_grpc as datasets_v1_dataset_query_service_pb2_grpc
from acme.notifications.v1 import notification_query_service_pb2 as notifications_v1_notification_query_service_pb2
from acme.notifications.v1 import (
    notification_query_service_pb2_grpc as notifications_v1_notification_query_service_pb2_grpc,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2 as ratelimiting_v1_rate_limit_calculation_service_pb2,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2_grpc as ratelimiting_v1_rate_limit_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportDatasetsTokenRecord:
    """What export_datasets_token keeps of each BrowseDatasets response."""

    next_page_token: str
    correlation_id: str


class ExportDatasetsTokenWriter(Protocol):
    """Where export_datasets_token hands each record."""

    async def forward(self, record: ExportDatasetsTokenRecord) -> None: ...


class ExportDatasetsTokenNotificationQuery:
    """Hands records to acme.notifications.v1.NotificationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_query_service_pb2_grpc.NotificationQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportDatasetsTokenRecord) -> None:
        await self.stub.SummarizeNotifications(
            notifications_v1_notification_query_service_pb2.SummarizeNotificationsRequest(
                details=notifications_v1_notification_query_service_pb2.SummarizeNotificationsRequest.Details(
                    cron=record.correlation_id,
                    format=record.next_page_token,
                ),
            ),
            timeout=15,
        )


class ExportDatasetsTokenRateLimitCalculation:
    """Passes records to acme.ratelimiting.v1.RateLimitCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_calculation_service_pb2_grpc.RateLimitCalculationServiceStub(channel)

    async def forward(self, record: ExportDatasetsTokenRecord) -> None:
        await self.stub.EstimateRateLimit(
            ratelimiting_v1_rate_limit_calculation_service_pb2.EstimateRateLimitRequest(
                rate_limit_id=record.correlation_id,
            ),
            timeout=15,
        )


async def export_datasets_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetQueryService/BrowseDatasets and hands what it keeps to the sink of its kind."""
    source = datasets_v1_dataset_query_service_pb2_grpc.DatasetQueryServiceStub(channel)
    found = await source.BrowseDatasets(
        datasets_v1_dataset_query_service_pb2.BrowseDatasetsRequest(order_by="nightly-export-datasets-token"),
        timeout=15,
    )
    item = ExportDatasetsTokenRecord(
        next_page_token=normalize(found.page_info.next_page_token),
        correlation_id=normalize(found.result.correlation_id),
    )
    for sink in (
        ExportDatasetsTokenNotificationQuery(channel),
        ExportDatasetsTokenRateLimitCalculation(channel),
    ):
        await sink.forward(item)
