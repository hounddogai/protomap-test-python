"""Replay supplier message: reads acme.suppliers.v1.SupplierService/DeleteSupplier and hands what it keeps to
acme.fuel.v1.FuelCardQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.fuel.v1 import fuel_card_query_service_pb2 as fuel_v1_fuel_card_query_service_pb2
from acme.fuel.v1 import fuel_card_query_service_pb2_grpc as fuel_v1_fuel_card_query_service_pb2_grpc
from acme.suppliers.v1 import supplier_service_pb2 as suppliers_v1_supplier_service_pb2
from acme.suppliers.v1 import supplier_service_pb2_grpc as suppliers_v1_supplier_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplaySupplierMessageRecord:
    """What replay_supplier_message keeps of each DeleteSupplier response."""

    message: str
    correlation_id: str


class ReplaySupplierMessageFuelCardQuery:
    """Writes records to acme.fuel.v1.FuelCardQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fuel_v1_fuel_card_query_service_pb2_grpc.FuelCardQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ReplaySupplierMessageRecord) -> None:
        await self.stub.BrowseFuelCards(
            fuel_v1_fuel_card_query_service_pb2.BrowseFuelCardsRequest(
                order_by=record.message,
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
            ),
            timeout=5,
        )


async def replay_supplier_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.suppliers.v1.SupplierService/DeleteSupplier and hands what it keeps to
    acme.fuel.v1.FuelCardQueryService.
    """
    origin = suppliers_v1_supplier_service_pb2_grpc.SupplierServiceStub(channel)
    reply = await origin.DeleteSupplier(
        suppliers_v1_supplier_service_pb2.DeleteSupplierRequest(supplier_id="nightly-replay-supplier-message"),
        timeout=5,
    )
    record = ReplaySupplierMessageRecord(
        message=reply.result.message,
        correlation_id=reply.result.correlation_id,
    )
    await ReplaySupplierMessageFuelCardQuery(channel).forward(record)
