"""Settle lineage edge conflict status: reads acme.lineage.v1.LineageEdgeSyncService/ResolveLineageEdgeConflict and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.fanportal.v1 import fan_session_service_pb2 as fanportal_v1_fan_session_service_pb2
from acme.fanportal.v1 import fan_session_service_pb2_grpc as fanportal_v1_fan_session_service_pb2_grpc
from acme.fanportal.v1 import fanportal_pb2 as fanportal_v1_fanportal_pb2
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2 as forecasting_v1_forecast_model_approval_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2_grpc as forecasting_v1_forecast_model_approval_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_sync_service_pb2 as lineage_v1_lineage_edge_sync_service_pb2
from acme.lineage.v1 import lineage_edge_sync_service_pb2_grpc as lineage_v1_lineage_edge_sync_service_pb2_grpc
from acme.promotions.v1 import promotion_calculation_service_pb2 as promotions_v1_promotion_calculation_service_pb2
from acme.promotions.v1 import (
    promotion_calculation_service_pb2_grpc as promotions_v1_promotion_calculation_service_pb2_grpc,
)
from acme.promotions.v1 import promotions_pb2 as promotions_v1_promotions_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettleLineageEdgeConflictStatusRecord:
    """What settle_lineage_edge_conflict_status keeps of each ResolveLineageEdgeConflict response."""

    status: str
    correlation_id: str
    reference_id: str


class SettleLineageEdgeConflictStatusDestination(Protocol):
    """Where settle_lineage_edge_conflict_status hands each record."""

    async def write(self, record: SettleLineageEdgeConflictStatusRecord) -> None: ...


class SettleLineageEdgeConflictStatusFanSession:
    """Writes records to acme.fanportal.v1.FanSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fanportal_v1_fan_session_service_pb2_grpc.FanSessionServiceStub(channel)

    async def write(self, record: SettleLineageEdgeConflictStatusRecord) -> None:
        await self.stub.CreateFanSession(
            fanportal_v1_fan_session_service_pb2.CreateFanSessionRequest(
                fan_session=fanportal_v1_fanportal_pb2.FanSession(
                    subject=record.reference_id,
                    fan_session_id=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class SettleLineageEdgeConflictStatusPromotionCalculation:
    """Hands records to acme.promotions.v1.PromotionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = promotions_v1_promotion_calculation_service_pb2_grpc.PromotionCalculationServiceStub(channel)

    async def write(self, record: SettleLineageEdgeConflictStatusRecord) -> None:
        await self.stub.QuotePromotion(
            promotions_v1_promotion_calculation_service_pb2.QuotePromotionRequest(
                promotion=promotions_v1_promotions_pb2.Promotion(name=record.reference_id),
            ),
            timeout=15,
        )


class SettleLineageEdgeConflictStatusForecastModelApproval:
    """Hands records to acme.forecasting.v1.ForecastModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_approval_service_pb2_grpc.ForecastModelApprovalServiceStub(channel)

    @retry_transient
    async def write(self, record: SettleLineageEdgeConflictStatusRecord) -> None:
        await self.stub.ListPendingForecastModels(
            forecasting_v1_forecast_model_approval_service_pb2.ListPendingForecastModelsRequest(
                filter=forecasting_v1_forecast_model_approval_service_pb2.ListPendingForecastModelsRequest.Filter(
                    owner_id=record.correlation_id,
                ),
            ),
            timeout=15,
        )


async def settle_lineage_edge_conflict_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeSyncService/ResolveLineageEdgeConflict and hands what it keeps to the sink
    of its kind.
    """
    upstream = lineage_v1_lineage_edge_sync_service_pb2_grpc.LineageEdgeSyncServiceStub(channel)
    reply = await upstream.ResolveLineageEdgeConflict(
        lineage_v1_lineage_edge_sync_service_pb2.ResolveLineageEdgeConflictRequest(reason="live-settle-lineage-edge-conflict-status"),
        timeout=15,
    )
    entry = SettleLineageEdgeConflictStatusRecord(
        status=reply.result.status,
        correlation_id=reply.result.correlation_id,
        reference_id=reply.outcome.reference_id,
    )
    sinks: list[SettleLineageEdgeConflictStatusDestination] = [
        SettleLineageEdgeConflictStatusFanSession(channel),
        SettleLineageEdgeConflictStatusPromotionCalculation(channel),
        SettleLineageEdgeConflictStatusForecastModelApproval(channel),
    ]
    await sinks[2].write(entry)
