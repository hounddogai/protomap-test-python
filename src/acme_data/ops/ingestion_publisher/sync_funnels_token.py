"""Sync funnels token: reads acme.analytics.v1.FunnelQueryService/ResolveFunnels and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_query_service_pb2 as analytics_v1_funnel_query_service_pb2
from acme.analytics.v1 import funnel_query_service_pb2_grpc as analytics_v1_funnel_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.metrics.v1 import metric_alert_notification_service_pb2 as metrics_v1_metric_alert_notification_service_pb2
from acme.metrics.v1 import (
    metric_alert_notification_service_pb2_grpc as metrics_v1_metric_alert_notification_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_reporting_service_pb2 as modelregistry_v1_model_version_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_reporting_service_pb2_grpc as modelregistry_v1_model_version_reporting_service_pb2_grpc,
)
from acme.performers.v1 import performer_query_service_pb2 as performers_v1_performer_query_service_pb2
from acme.performers.v1 import performer_query_service_pb2_grpc as performers_v1_performer_query_service_pb2_grpc


@dataclass(frozen=True)
class SyncFunnelsTokenRecord:
    """What sync_funnels_token keeps of each ResolveFunnels response."""

    next_page_token: str
    status: str


class SyncFunnelsTokenSink(Protocol):
    """Where sync_funnels_token hands each record."""

    async def deliver(self, record: SyncFunnelsTokenRecord) -> None: ...


class SyncFunnelsTokenPerformerQuery:
    """Sends records to acme.performers.v1.PerformerQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = performers_v1_performer_query_service_pb2_grpc.PerformerQueryServiceStub(channel)

    async def deliver(self, record: SyncFunnelsTokenRecord) -> None:
        await self.stub.BrowsePerformers(
            performers_v1_performer_query_service_pb2.BrowsePerformersRequest(
                filter=performers_v1_performer_query_service_pb2.BrowsePerformersRequest.Filter(
                    owner_id=record.next_page_token,
                ),
            ),
            timeout=30,
        )


class SyncFunnelsTokenModelVersionReporting:
    """Sends records to acme.modelregistry.v1.ModelVersionReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_reporting_service_pb2_grpc.ModelVersionReportingServiceStub(channel)

    async def deliver(self, record: SyncFunnelsTokenRecord) -> None:
        await self.stub.CountModelVersionTotals(
            modelregistry_v1_model_version_reporting_service_pb2.CountModelVersionTotalsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.next_page_token),
                order_by=record.status,
            ),
            timeout=30,
        )


class SyncFunnelsTokenMetricAlertNotification:
    """Writes records to acme.metrics.v1.MetricAlertNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_notification_service_pb2_grpc.MetricAlertNotificationServiceStub(channel)

    async def deliver(self, record: SyncFunnelsTokenRecord) -> None:
        await self.stub.SubscribeMetricAlertUpdates(
            metrics_v1_metric_alert_notification_service_pb2.SubscribeMetricAlertUpdatesRequest(
                details=metrics_v1_metric_alert_notification_service_pb2.SubscribeMetricAlertUpdatesRequest.Details(
                    channel=record.next_page_token,
                ),
            ),
            timeout=30,
        )


async def sync_funnels_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.FunnelQueryService/ResolveFunnels and hands what it keeps to the sink of its kind."""
    origin = analytics_v1_funnel_query_service_pb2_grpc.FunnelQueryServiceStub(channel)
    response = await origin.ResolveFunnels(analytics_v1_funnel_query_service_pb2.ResolveFunnelsRequest(), timeout=30)
    item = SyncFunnelsTokenRecord(
        next_page_token=response.page_info.next_page_token,
        status=response.result.status,
    )
    sinks: list[SyncFunnelsTokenSink] = [
        SyncFunnelsTokenPerformerQuery(channel),
        SyncFunnelsTokenModelVersionReporting(channel),
        SyncFunnelsTokenMetricAlertNotification(channel),
    ]
    await sinks[1].deliver(item)
