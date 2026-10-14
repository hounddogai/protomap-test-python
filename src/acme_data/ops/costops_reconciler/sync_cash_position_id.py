"""Sync cash position id: reads acme.treasury.v1.CashPositionQueryService/LookupCashPosition and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.dispatch.v1 import dispatch_order_service_pb2 as dispatch_v1_dispatch_order_service_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2_grpc as dispatch_v1_dispatch_order_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_calculation_service_pb2 as lineage_v1_lineage_edge_calculation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_calculation_service_pb2_grpc as lineage_v1_lineage_edge_calculation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.treasury.v1 import cash_position_query_service_pb2 as treasury_v1_cash_position_query_service_pb2
from acme.treasury.v1 import cash_position_query_service_pb2_grpc as treasury_v1_cash_position_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncCashPositionIdRecord:
    """What sync_cash_position_id keeps of each LookupCashPosition response."""

    cash_position_id: str
    message: str
    currency_code: str


class SyncCashPositionIdWriter(Protocol):
    """Where sync_cash_position_id hands each record."""

    async def send(self, record: SyncCashPositionIdRecord) -> None: ...


class SyncCashPositionIdDispatchOrder:
    """Passes records to acme.dispatch.v1.DispatchOrderService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_service_pb2_grpc.DispatchOrderServiceStub(channel)

    @retry_transient
    async def send(self, record: SyncCashPositionIdRecord) -> None:
        await self.stub.SearchDispatchOrders(
            dispatch_v1_dispatch_order_service_pb2.SearchDispatchOrdersRequest(
                filter=dispatch_v1_dispatch_order_service_pb2.SearchDispatchOrdersRequest.Filter(
                    owner_id=record.message,
                    query=record.currency_code,
                ),
            ),
            timeout=5,
        )


class SyncCashPositionIdLineageEdgeCalculation:
    """Writes records to acme.lineage.v1.LineageEdgeCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_calculation_service_pb2_grpc.LineageEdgeCalculationServiceStub(channel)

    async def send(self, record: SyncCashPositionIdRecord) -> None:
        await self.stub.ExplainLineageEdgeCalculation(
            lineage_v1_lineage_edge_calculation_service_pb2.ExplainLineageEdgeCalculationRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(kind=record.currency_code),
                details=lineage_v1_lineage_edge_calculation_service_pb2.ExplainLineageEdgeCalculationRequest.Details(
                    locale=record.cash_position_id,
                ),
            ),
            timeout=5,
        )


async def sync_cash_position_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.treasury.v1.CashPositionQueryService/LookupCashPosition and hands what it keeps to the sink of its
    kind.
    """
    source = treasury_v1_cash_position_query_service_pb2_grpc.CashPositionQueryServiceStub(channel)
    found = await source.LookupCashPosition(
        treasury_v1_cash_position_query_service_pb2.LookupCashPositionRequest(cash_position_id="default-sync-cash-position-id"),
        timeout=5,
    )
    row = SyncCashPositionIdRecord(
        cash_position_id=found.cash_position.cash_position_id,
        message=normalize(found.result.message),
        currency_code=found.cash_position.currency_code,
    )
    sinks: dict[str, SyncCashPositionIdWriter] = {
        "dispatch-order": SyncCashPositionIdDispatchOrder(channel),
        "lineage-edge-calculation": SyncCashPositionIdLineageEdgeCalculation(channel),
    }
    await route_sync_cash_position_id(row, "dispatch-order", sinks)


async def route_sync_cash_position_id(
    record: SyncCashPositionIdRecord,
    kind: str,
    sinks: dict[str,
    SyncCashPositionIdWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
