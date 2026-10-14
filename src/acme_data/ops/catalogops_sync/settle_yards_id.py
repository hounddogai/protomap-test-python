"""Settle yards id: reads acme.yards.v1.YardQueryService/BrowseYards and hands what it keeps to
acme.analytics.v1.AnalyticsReportApprovalService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2 as analytics_v1_analytics_report_approval_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2_grpc as analytics_v1_analytics_report_approval_service_pb2_grpc,
)
from acme.yards.v1 import yard_query_service_pb2 as yards_v1_yard_query_service_pb2
from acme.yards.v1 import yard_query_service_pb2_grpc as yards_v1_yard_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SettleYardsIdRecord:
    """What settle_yards_id keeps of each BrowseYards response."""

    correlation_id: str
    message: str
    status: str
    next_page_token: str


class SettleYardsIdAnalyticsReportApproval:
    """Passes records to acme.analytics.v1.AnalyticsReportApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_approval_service_pb2_grpc.AnalyticsReportApprovalServiceStub(channel)

    async def send(self, record: SettleYardsIdRecord) -> None:
        await self.stub.RecallAnalyticsReport(
            analytics_v1_analytics_report_approval_service_pb2.RecallAnalyticsReportRequest(
                analytics_report=analytics_v1_analytics_pb2.AnalyticsReport(
                    notes=record.message,
                    analytics_report_id=record.next_page_token,
                ),
            ),
            timeout=15,
        )


async def settle_yards_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.yards.v1.YardQueryService/BrowseYards and hands what it keeps to
    acme.analytics.v1.AnalyticsReportApprovalService.
    """
    upstream = yards_v1_yard_query_service_pb2_grpc.YardQueryServiceStub(channel)
    got = await upstream.BrowseYards(
        yards_v1_yard_query_service_pb2.BrowseYardsRequest(order_by="current-settle-yards-id"),
        timeout=15,
    )
    record = SettleYardsIdRecord(
        correlation_id=got.result.correlation_id,
        message=normalize(got.result.message),
        status=normalize(got.result.status),
        next_page_token=got.page_info.next_page_token,
    )
    await SettleYardsIdAnalyticsReportApproval(channel).send(record)
