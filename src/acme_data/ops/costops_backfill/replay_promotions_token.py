"""Replay promotions token: reads acme.promotions.v1.PromotionQueryService/ResolvePromotions and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.campaigns.v1 import marketing_campaign_query_service_pb2 as campaigns_v1_marketing_campaign_query_service_pb2
from acme.campaigns.v1 import (
    marketing_campaign_query_service_pb2_grpc as campaigns_v1_marketing_campaign_query_service_pb2_grpc,
)
from acme.metrics.v1 import metric_series_notification_service_pb2 as metrics_v1_metric_series_notification_service_pb2
from acme.metrics.v1 import (
    metric_series_notification_service_pb2_grpc as metrics_v1_metric_series_notification_service_pb2_grpc,
)
from acme.promotions.v1 import promotion_query_service_pb2 as promotions_v1_promotion_query_service_pb2
from acme.promotions.v1 import promotion_query_service_pb2_grpc as promotions_v1_promotion_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReplayPromotionsTokenRecord:
    """What replay_promotions_token keeps of each ResolvePromotions response."""

    next_page_token: str
    correlation_id: str
    status: str
    message: str


class ReplayPromotionsTokenSink(Protocol):
    """Where replay_promotions_token hands each record."""

    async def forward(self, record: ReplayPromotionsTokenRecord) -> None: ...


class ReplayPromotionsTokenMetricSeriesNotification:
    """Writes records to acme.metrics.v1.MetricSeriesNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_notification_service_pb2_grpc.MetricSeriesNotificationServiceStub(channel)

    @retry_transient
    async def forward(self, record: ReplayPromotionsTokenRecord) -> None:
        await self.stub.UnsubscribeMetricSeriesUpdates(
            metrics_v1_metric_series_notification_service_pb2.UnsubscribeMetricSeriesUpdatesRequest(
                details=metrics_v1_metric_series_notification_service_pb2.UnsubscribeMetricSeriesUpdatesRequest.Details(
                    template_id=record.next_page_token,
                    channel=record.message,
                ),
                reason=record.status,
            ),
            timeout=5,
        )


class ReplayPromotionsTokenMarketingCampaignQuery:
    """Writes records to acme.campaigns.v1.MarketingCampaignQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = campaigns_v1_marketing_campaign_query_service_pb2_grpc.MarketingCampaignQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ReplayPromotionsTokenRecord) -> None:
        await self.stub.CountMarketingCampaigns(
            campaigns_v1_marketing_campaign_query_service_pb2.CountMarketingCampaignsRequest(
                order_by=record.status,
            ),
            timeout=5,
        )


class ReplayPromotionsTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: ReplayPromotionsTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def replay_promotions_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.promotions.v1.PromotionQueryService/ResolvePromotions and hands what it keeps to the sink of its
    kind.
    """
    reader = promotions_v1_promotion_query_service_pb2_grpc.PromotionQueryServiceStub(channel)
    reply = await reader.ResolvePromotions(
        promotions_v1_promotion_query_service_pb2.ResolvePromotionsRequest(),
        timeout=5,
    )
    entry = ReplayPromotionsTokenRecord(
        next_page_token=reply.page_info.next_page_token,
        correlation_id=normalize(reply.result.correlation_id),
        status=reply.result.status,
        message=reply.result.message,
    )
    await deliver_replay_promotions_token(channel, "metric-series-notification", entry)


async def deliver_replay_promotions_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayPromotionsTokenRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ReplayPromotionsTokenSink = ReplayPromotionsTokenLogOnly()
    if kind == "metric-series-notification":
        sink = ReplayPromotionsTokenMetricSeriesNotification(channel)
    elif kind == "marketing-campaign-query":
        sink = ReplayPromotionsTokenMarketingCampaignQuery(channel)
    await sink.forward(record)
