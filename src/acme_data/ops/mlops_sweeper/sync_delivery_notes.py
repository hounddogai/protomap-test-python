"""Sync delivery notes: reads acme.deliveries.v1.DeliveryQueryService/LookupDelivery and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.deliveries.v1 import delivery_query_service_pb2 as deliveries_v1_delivery_query_service_pb2
from acme.deliveries.v1 import delivery_query_service_pb2_grpc as deliveries_v1_delivery_query_service_pb2_grpc
from acme.promotions.v1 import promotion_calculation_service_pb2 as promotions_v1_promotion_calculation_service_pb2
from acme.promotions.v1 import (
    promotion_calculation_service_pb2_grpc as promotions_v1_promotion_calculation_service_pb2_grpc,
)
from acme.yards.v1 import yard_query_service_pb2 as yards_v1_yard_query_service_pb2
from acme.yards.v1 import yard_query_service_pb2_grpc as yards_v1_yard_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncDeliveryNotesRecord:
    """What sync_delivery_notes keeps of each LookupDelivery response."""

    notes: str
    correlation_id: str


class SyncDeliveryNotesWriter(Protocol):
    """Where sync_delivery_notes hands each record."""

    async def apply(self, record: SyncDeliveryNotesRecord) -> None: ...


class SyncDeliveryNotesYardQuery:
    """Sends records to acme.yards.v1.YardQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_query_service_pb2_grpc.YardQueryServiceStub(channel)

    @retry_transient
    async def apply(self, record: SyncDeliveryNotesRecord) -> None:
        await self.stub.BrowseYards(
            yards_v1_yard_query_service_pb2.BrowseYardsRequest(
                filter=yards_v1_yard_query_service_pb2.BrowseYardsRequest.Filter(region=record.correlation_id),
                page=common_v1_paging_pb2.PageRequest(page_token=record.notes),
            ),
            timeout=15,
        )


class SyncDeliveryNotesPromotionCalculation:
    """Sends records to acme.promotions.v1.PromotionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = promotions_v1_promotion_calculation_service_pb2_grpc.PromotionCalculationServiceStub(channel)

    async def apply(self, record: SyncDeliveryNotesRecord) -> None:
        await self.stub.GetPromotionRates(
            promotions_v1_promotion_calculation_service_pb2.GetPromotionRatesRequest(
                promotion_id=record.correlation_id,
            ),
            timeout=15,
        )


async def sync_delivery_notes(channel: grpc.aio.Channel) -> None:
    """Reads acme.deliveries.v1.DeliveryQueryService/LookupDelivery and hands what it keeps to the sink of its kind."""
    upstream = deliveries_v1_delivery_query_service_pb2_grpc.DeliveryQueryServiceStub(channel)
    got = await upstream.LookupDelivery(
        deliveries_v1_delivery_query_service_pb2.LookupDeliveryRequest(delivery_id="primary-sync-delivery-notes"),
        timeout=15,
    )
    item = SyncDeliveryNotesRecord(
        notes=got.delivery.notes,
        correlation_id=got.result.correlation_id,
    )
    sinks: list[SyncDeliveryNotesWriter] = [
        SyncDeliveryNotesYardQuery(channel),
        SyncDeliveryNotesPromotionCalculation(channel),
    ]
    await sinks[1].apply(item)
