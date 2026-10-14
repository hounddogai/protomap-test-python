"""Backfill feature values kind: reads acme.featurestore.v1.FeatureValueSyncService/SyncFeatureValues and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2 as analytics_v1_funnel_calculation_service_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2_grpc as analytics_v1_funnel_calculation_service_pb2_grpc
from acme.checkout.v1 import checkout_session_query_service_pb2 as checkout_v1_checkout_session_query_service_pb2
from acme.checkout.v1 import (
    checkout_session_query_service_pb2_grpc as checkout_v1_checkout_session_query_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_value_sync_service_pb2 as featurestore_v1_feature_value_sync_service_pb2
from acme.featurestore.v1 import (
    feature_value_sync_service_pb2_grpc as featurestore_v1_feature_value_sync_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_reporting_service_pb2 as lineage_v1_lineage_edge_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_edge_reporting_service_pb2_grpc as lineage_v1_lineage_edge_reporting_service_pb2_grpc,
)
from acme.treasury.v1 import cash_position_query_service_pb2 as treasury_v1_cash_position_query_service_pb2
from acme.treasury.v1 import cash_position_query_service_pb2_grpc as treasury_v1_cash_position_query_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillFeatureValuesKindRecord:
    """What backfill_feature_values_kind keeps of each SyncFeatureValues response."""

    kind: str
    message: str


class BackfillFeatureValuesKindDestination(Protocol):
    """Where backfill_feature_values_kind hands each record."""

    async def apply(self, record: BackfillFeatureValuesKindRecord) -> None: ...


class BackfillFeatureValuesKindCashPositionQuery:
    """Writes records to acme.treasury.v1.CashPositionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = treasury_v1_cash_position_query_service_pb2_grpc.CashPositionQueryServiceStub(channel)

    async def apply(self, record: BackfillFeatureValuesKindRecord) -> None:
        await self.stub.SummarizeCashPositions(
            treasury_v1_cash_position_query_service_pb2.SummarizeCashPositionsRequest(
                details=treasury_v1_cash_position_query_service_pb2.SummarizeCashPositionsRequest.Details(
                    format=record.kind,
                ),
            ),
            timeout=30,
        )


class BackfillFeatureValuesKindFunnelCalculation:
    """Sends records to acme.analytics.v1.FunnelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_calculation_service_pb2_grpc.FunnelCalculationServiceStub(channel)

    async def apply(self, record: BackfillFeatureValuesKindRecord) -> None:
        await self.stub.SimulateFunnel(
            analytics_v1_funnel_calculation_service_pb2.SimulateFunnelRequest(
                funnel=analytics_v1_analytics_pb2.Funnel(description=record.kind),
                reason=record.message,
            ),
            timeout=30,
        )


class BackfillFeatureValuesKindCheckoutSessionQuery:
    """Sends records to acme.checkout.v1.CheckoutSessionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = checkout_v1_checkout_session_query_service_pb2_grpc.CheckoutSessionQueryServiceStub(channel)

    async def apply(self, record: BackfillFeatureValuesKindRecord) -> None:
        await self.stub.LookupCheckoutSession(
            checkout_v1_checkout_session_query_service_pb2.LookupCheckoutSessionRequest(
                checkout_session_id=record.kind,
            ),
            timeout=30,
        )


class BackfillFeatureValuesKindLineageEdgeReporting:
    """Sends records to acme.lineage.v1.LineageEdgeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_reporting_service_pb2_grpc.LineageEdgeReportingServiceStub(channel)

    async def apply(self, record: BackfillFeatureValuesKindRecord) -> None:
        await self.stub.GenerateLineageEdgeReport(
            lineage_v1_lineage_edge_reporting_service_pb2.GenerateLineageEdgeReportRequest(
                details=lineage_v1_lineage_edge_reporting_service_pb2.GenerateLineageEdgeReportRequest.Details(
                    format=record.message,
                ),
            ),
            timeout=30,
        )


class BackfillFeatureValuesKindLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: BackfillFeatureValuesKindRecord) -> None:
        log.info("no sink for record %s", record.kind)


async def backfill_feature_values_kind(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueSyncService/SyncFeatureValues and hands what it keeps to the sink of
    its kind.
    """
    origin = featurestore_v1_feature_value_sync_service_pb2_grpc.FeatureValueSyncServiceStub(channel)
    response = await origin.SyncFeatureValues(
        featurestore_v1_feature_value_sync_service_pb2.SyncFeatureValuesRequest(reason="current-backfill-feature-values-kind"),
        timeout=30,
    )
    entry = BackfillFeatureValuesKindRecord(
        kind=response.feature_value.kind,
        message=response.result.message,
    )
    await deliver_backfill_feature_values_kind(channel, "checkout-session-query", entry)


async def deliver_backfill_feature_values_kind(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillFeatureValuesKindRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: BackfillFeatureValuesKindDestination = BackfillFeatureValuesKindLogOnly()
    if kind == "cash-position-query":
        sink = BackfillFeatureValuesKindCashPositionQuery(channel)
    elif kind == "funnel-calculation":
        sink = BackfillFeatureValuesKindFunnelCalculation(channel)
    elif kind == "checkout-session-query":
        sink = BackfillFeatureValuesKindCheckoutSessionQuery(channel)
    elif kind == "lineage-edge-reporting":
        sink = BackfillFeatureValuesKindLineageEdgeReporting(channel)
    await sink.apply(record)
