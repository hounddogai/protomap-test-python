"""Hand off driver home id: reads acme.driverapp.v1.DriverHomeService/GetDriverHome and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.driverapp.v1 import driver_home_service_pb2 as driverapp_v1_driver_home_service_pb2
from acme.driverapp.v1 import driver_home_service_pb2_grpc as driverapp_v1_driver_home_service_pb2_grpc
from acme.fuel.v1 import fuel_card_query_service_pb2 as fuel_v1_fuel_card_query_service_pb2
from acme.fuel.v1 import fuel_card_query_service_pb2_grpc as fuel_v1_fuel_card_query_service_pb2_grpc
from acme.lineage.v1 import lineage_node_query_service_pb2 as lineage_v1_lineage_node_query_service_pb2
from acme.lineage.v1 import lineage_node_query_service_pb2_grpc as lineage_v1_lineage_node_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffDriverHomeIdRecord:
    """What hand_off_driver_home_id keeps of each GetDriverHome response."""

    correlation_id: str
    status: str


class HandOffDriverHomeIdWriter(Protocol):
    """Where hand_off_driver_home_id hands each record."""

    async def forward(self, record: HandOffDriverHomeIdRecord) -> None: ...


class HandOffDriverHomeIdLineageNodeQuery:
    """Sends records to acme.lineage.v1.LineageNodeQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_query_service_pb2_grpc.LineageNodeQueryServiceStub(channel)

    async def forward(self, record: HandOffDriverHomeIdRecord) -> None:
        await self.stub.BrowseLineageNodes(
            lineage_v1_lineage_node_query_service_pb2.BrowseLineageNodesRequest(
                filter=lineage_v1_lineage_node_query_service_pb2.BrowseLineageNodesRequest.Filter(query=record.status),
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
            ),
            timeout=30,
        )


class HandOffDriverHomeIdFuelCardQuery:
    """Sends records to acme.fuel.v1.FuelCardQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fuel_v1_fuel_card_query_service_pb2_grpc.FuelCardQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: HandOffDriverHomeIdRecord) -> None:
        await self.stub.BrowseFuelCards(
            fuel_v1_fuel_card_query_service_pb2.BrowseFuelCardsRequest(
                order_by=record.status,
                filter=fuel_v1_fuel_card_query_service_pb2.BrowseFuelCardsRequest.Filter(region=record.correlation_id),
            ),
            timeout=30,
        )


async def hand_off_driver_home_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.driverapp.v1.DriverHomeService/GetDriverHome and hands what it keeps to the sink of its kind."""
    origin = driverapp_v1_driver_home_service_pb2_grpc.DriverHomeServiceStub(channel)
    response = await origin.GetDriverHome(
        driverapp_v1_driver_home_service_pb2.GetDriverHomeRequest(driver_home_id="live-hand-off-driver-home-id"),
        timeout=30,
    )
    record = HandOffDriverHomeIdRecord(
        correlation_id=response.result.correlation_id,
        status=normalize(response.result.status),
    )
    sinks: dict[str, HandOffDriverHomeIdWriter] = {
        "lineage-node-query": HandOffDriverHomeIdLineageNodeQuery(channel),
        "fuel-card-query": HandOffDriverHomeIdFuelCardQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "fuel-card-query":
            continue
        await sink.forward(record)
