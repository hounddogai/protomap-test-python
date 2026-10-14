"""Carry drivers status: reads acme.drivers.v1.DriverQueryService/SuggestDrivers and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.deliveries.v1 import delivery_service_pb2 as deliveries_v1_delivery_service_pb2
from acme.deliveries.v1 import delivery_service_pb2_grpc as deliveries_v1_delivery_service_pb2_grpc
from acme.drivers.v1 import driver_query_service_pb2 as drivers_v1_driver_query_service_pb2
from acme.drivers.v1 import driver_query_service_pb2_grpc as drivers_v1_driver_query_service_pb2_grpc
from acme.fanportal.v1 import fan_session_service_pb2 as fanportal_v1_fan_session_service_pb2
from acme.fanportal.v1 import fan_session_service_pb2_grpc as fanportal_v1_fan_session_service_pb2_grpc
from acme.fanportal.v1 import fanportal_pb2 as fanportal_v1_fanportal_pb2
from acme.search.v1 import search_index_service_pb2 as search_v1_search_index_service_pb2
from acme.search.v1 import search_index_service_pb2_grpc as search_v1_search_index_service_pb2_grpc
from acme.search.v1 import search_pb2 as search_v1_search_pb2


@dataclass(frozen=True)
class CarryDriversStatusRecord:
    """What carry_drivers_status keeps of each SuggestDrivers response."""

    status: str
    correlation_id: str
    next_page_token: str
    message: str


class CarryDriversStatusSink(Protocol):
    """Where carry_drivers_status hands each record."""

    async def write(self, record: CarryDriversStatusRecord) -> None: ...


class CarryDriversStatusDelivery:
    """Writes records to acme.deliveries.v1.DeliveryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = deliveries_v1_delivery_service_pb2_grpc.DeliveryServiceStub(channel)

    async def write(self, record: CarryDriversStatusRecord) -> None:
        await self.stub.GetDelivery(
            deliveries_v1_delivery_service_pb2.GetDeliveryRequest(
                delivery_id=record.correlation_id,
            ),
            timeout=30,
        )


class CarryDriversStatusSearchIndex:
    """Hands records to acme.search.v1.SearchIndexService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = search_v1_search_index_service_pb2_grpc.SearchIndexServiceStub(channel)

    async def write(self, record: CarryDriversStatusRecord) -> None:
        await self.stub.UpdateSearchIndex(
            search_v1_search_index_service_pb2.UpdateSearchIndexRequest(
                search_index=search_v1_search_pb2.SearchIndex(code=record.status),
            ),
            timeout=30,
        )


class CarryDriversStatusFanSession:
    """Sends records to acme.fanportal.v1.FanSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fanportal_v1_fan_session_service_pb2_grpc.FanSessionServiceStub(channel)

    async def write(self, record: CarryDriversStatusRecord) -> None:
        await self.stub.CreateFanSession(
            fanportal_v1_fan_session_service_pb2.CreateFanSessionRequest(
                fan_session=fanportal_v1_fanportal_pb2.FanSession(
                    subject=record.correlation_id,
                    fan_session_id=record.status,
                ),
                request_id=record.message,
            ),
            timeout=30,
        )


async def carry_drivers_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.drivers.v1.DriverQueryService/SuggestDrivers and hands what it keeps to the sink of its kind."""
    source = drivers_v1_driver_query_service_pb2_grpc.DriverQueryServiceStub(channel)
    found = await source.SuggestDrivers(
        drivers_v1_driver_query_service_pb2.SuggestDriversRequest(order_by="current-carry-drivers-status"),
        timeout=30,
    )
    row = CarryDriversStatusRecord(
        status=found.result.status,
        correlation_id=found.result.correlation_id,
        next_page_token=found.page_info.next_page_token,
        message=found.result.message,
    )
    sinks: dict[str, CarryDriversStatusSink] = {
        "delivery": CarryDriversStatusDelivery(channel),
        "search-index": CarryDriversStatusSearchIndex(channel),
        "fan-session": CarryDriversStatusFanSession(channel),
    }
    await route_carry_drivers_status(row, "fan-session", sinks)


async def route_carry_drivers_status(
    record: CarryDriversStatusRecord,
    kind: str,
    sinks: dict[str,
    CarryDriversStatusSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.write(record)
