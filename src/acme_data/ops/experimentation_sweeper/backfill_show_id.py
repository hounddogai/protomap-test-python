"""Backfill show id: reads acme.shows.v1.ShowCalculationService/SimulateShow and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import (
    customer_segment_validation_service_pb2 as customers_v1_customer_segment_validation_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_validation_service_pb2_grpc as customers_v1_customer_segment_validation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.lineage.v1 import lineage_edge_calculation_service_pb2 as lineage_v1_lineage_edge_calculation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_calculation_service_pb2_grpc as lineage_v1_lineage_edge_calculation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_sync_service_pb2 as lineage_v1_lineage_node_sync_service_pb2
from acme.lineage.v1 import lineage_node_sync_service_pb2_grpc as lineage_v1_lineage_node_sync_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.shows.v1 import show_calculation_service_pb2 as shows_v1_show_calculation_service_pb2
from acme.shows.v1 import show_calculation_service_pb2_grpc as shows_v1_show_calculation_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillShowIdRecord:
    """What backfill_show_id keeps of each SimulateShow response."""

    correlation_id: str
    title: str
    show_id: str


class BackfillShowIdWriter(Protocol):
    """Where backfill_show_id hands each record."""

    async def apply(self, record: BackfillShowIdRecord) -> None: ...


class BackfillShowIdLineageNodeSync:
    """Passes records to acme.lineage.v1.LineageNodeSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_sync_service_pb2_grpc.LineageNodeSyncServiceStub(channel)

    @retry_transient
    async def apply(self, record: BackfillShowIdRecord) -> None:
        await self.stub.ReconcileLineageNodes(
            lineage_v1_lineage_node_sync_service_pb2.ReconcileLineageNodesRequest(
                details=lineage_v1_lineage_node_sync_service_pb2.ReconcileLineageNodesRequest.Details(
                    resolution=record.title,
                ),
            ),
            timeout=5,
        )


class BackfillShowIdCustomerSegmentValidation:
    """Passes records to acme.customers.v1.CustomerSegmentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_validation_service_pb2_grpc.CustomerSegmentValidationServiceStub(
            channel,
        )

    async def apply(self, record: BackfillShowIdRecord) -> None:
        await self.stub.PreviewCustomerSegment(
            customers_v1_customer_segment_validation_service_pb2.PreviewCustomerSegmentRequest(
                customer_segment=customers_v1_customers_pb2.CustomerSegment(name=record.correlation_id),
            ),
            timeout=5,
        )


class BackfillShowIdLineageEdgeCalculation:
    """Writes records to acme.lineage.v1.LineageEdgeCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_calculation_service_pb2_grpc.LineageEdgeCalculationServiceStub(channel)

    async def apply(self, record: BackfillShowIdRecord) -> None:
        await self.stub.CalculateLineageEdge(
            lineage_v1_lineage_edge_calculation_service_pb2.CalculateLineageEdgeRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(kind=record.show_id),
                lineage_edge_id=record.title,
            ),
            timeout=5,
        )


async def backfill_show_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.shows.v1.ShowCalculationService/SimulateShow and hands what it keeps to the sink of its kind."""
    reader = shows_v1_show_calculation_service_pb2_grpc.ShowCalculationServiceStub(channel)
    got = await reader.SimulateShow(
        shows_v1_show_calculation_service_pb2.SimulateShowRequest(show_id="current-backfill-show-id"),
        timeout=5,
    )
    record = BackfillShowIdRecord(
        correlation_id=got.result.correlation_id,
        title=got.show.title,
        show_id=got.show.show_id,
    )
    sinks: dict[str, BackfillShowIdWriter] = {
        "lineage-node-sync": BackfillShowIdLineageNodeSync(channel),
        "customer-segment-validation": BackfillShowIdCustomerSegmentValidation(channel),
        "lineage-edge-calculation": BackfillShowIdLineageEdgeCalculation(channel),
    }
    sink = sinks.get(os.environ.get("BACKFILL_SHOW_ID_TARGET", ""))
    if sink is None:
        return
    await sink.apply(record)
