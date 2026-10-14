"""Settle funnels token: reads acme.analytics.v1.FunnelQueryService/BrowseFunnels and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_query_service_pb2 as analytics_v1_funnel_query_service_pb2
from acme.analytics.v1 import funnel_query_service_pb2_grpc as analytics_v1_funnel_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import preference_calculation_service_pb2 as customers_v1_preference_calculation_service_pb2
from acme.customers.v1 import (
    preference_calculation_service_pb2_grpc as customers_v1_preference_calculation_service_pb2_grpc,
)
from acme.tours.v1 import tour_query_service_pb2 as tours_v1_tour_query_service_pb2
from acme.tours.v1 import tour_query_service_pb2_grpc as tours_v1_tour_query_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettleFunnelsTokenRecord:
    """What settle_funnels_token keeps of each BrowseFunnels response."""

    next_page_token: str
    correlation_id: str
    status: str
    message: str


class SettleFunnelsTokenDestination(Protocol):
    """Where settle_funnels_token hands each record."""

    async def deliver(self, record: SettleFunnelsTokenRecord) -> None: ...


class SettleFunnelsTokenPreferenceCalculation:
    """Writes records to acme.customers.v1.PreferenceCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_calculation_service_pb2_grpc.PreferenceCalculationServiceStub(channel)

    async def deliver(self, record: SettleFunnelsTokenRecord) -> None:
        await self.stub.GetPreferenceRates(
            customers_v1_preference_calculation_service_pb2.GetPreferenceRatesRequest(
                preference_id=record.correlation_id,
            ),
            timeout=30,
        )


class SettleFunnelsTokenTourQuery:
    """Passes records to acme.tours.v1.TourQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = tours_v1_tour_query_service_pb2_grpc.TourQueryServiceStub(channel)

    async def deliver(self, record: SettleFunnelsTokenRecord) -> None:
        await self.stub.FindTours(
            tours_v1_tour_query_service_pb2.FindToursRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=30,
        )


class SettleFunnelsTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: SettleFunnelsTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def settle_funnels_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.FunnelQueryService/BrowseFunnels and hands what it keeps to the sink of its kind."""
    origin = analytics_v1_funnel_query_service_pb2_grpc.FunnelQueryServiceStub(channel)
    reply = await origin.BrowseFunnels(
        analytics_v1_funnel_query_service_pb2.BrowseFunnelsRequest(order_by="current-settle-funnels-token"),
        timeout=30,
    )
    row = SettleFunnelsTokenRecord(
        next_page_token=reply.page_info.next_page_token,
        correlation_id=normalize(reply.result.correlation_id),
        status=reply.result.status,
        message=reply.result.message,
    )
    await dispatch_settle_funnels_token(channel, "preference-calculation", row)


async def dispatch_settle_funnels_token(channel: grpc.aio.Channel, kind: str, record: SettleFunnelsTokenRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = SettleFunnelsTokenLogOnly().deliver
    if kind == "preference-calculation":
        write = SettleFunnelsTokenPreferenceCalculation(channel).deliver
    elif kind == "tour-query":
        write = SettleFunnelsTokenTourQuery(channel).deliver
    await write(record)
