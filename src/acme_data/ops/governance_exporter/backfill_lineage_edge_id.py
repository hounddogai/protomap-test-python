"""Backfill lineage edge id: reads acme.lineage.v1.LineageEdgeApprovalService/ApproveLineageEdge and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import feature_view_approval_service_pb2 as featurestore_v1_feature_view_approval_service_pb2
from acme.featurestore.v1 import (
    feature_view_approval_service_pb2_grpc as featurestore_v1_feature_view_approval_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.lending.v1 import loan_application_service_pb2 as lending_v1_loan_application_service_pb2
from acme.lending.v1 import loan_application_service_pb2_grpc as lending_v1_loan_application_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc
from acme.treasury.v1 import cash_position_service_pb2 as treasury_v1_cash_position_service_pb2
from acme.treasury.v1 import cash_position_service_pb2_grpc as treasury_v1_cash_position_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class BackfillLineageEdgeIdRecord:
    """What backfill_lineage_edge_id keeps of each ApproveLineageEdge response."""

    correlation_id: str
    lineage_edge_correlation_id: str


class BackfillLineageEdgeIdTarget(Protocol):
    """Where backfill_lineage_edge_id hands each record."""

    async def forward(self, record: BackfillLineageEdgeIdRecord) -> None: ...


class BackfillLineageEdgeIdFeatureViewApproval:
    """Hands records to acme.featurestore.v1.FeatureViewApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_approval_service_pb2_grpc.FeatureViewApprovalServiceStub(channel)

    async def forward(self, record: BackfillLineageEdgeIdRecord) -> None:
        await self.stub.CommentFeatureViewApproval(
            featurestore_v1_feature_view_approval_service_pb2.CommentFeatureViewApprovalRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(name=record.lineage_edge_correlation_id),
                reason=record.correlation_id,
            ),
            timeout=30,
        )


class BackfillLineageEdgeIdCashPosition:
    """Writes records to acme.treasury.v1.CashPositionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = treasury_v1_cash_position_service_pb2_grpc.CashPositionServiceStub(channel)

    async def forward(self, record: BackfillLineageEdgeIdRecord) -> None:
        await self.stub.GetCashPosition(
            treasury_v1_cash_position_service_pb2.GetCashPositionRequest(
                cash_position_id=record.lineage_edge_correlation_id,
            ),
            timeout=30,
        )


class BackfillLineageEdgeIdLoanApplication:
    """Hands records to acme.lending.v1.LoanApplicationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lending_v1_loan_application_service_pb2_grpc.LoanApplicationServiceStub(channel)

    async def forward(self, record: BackfillLineageEdgeIdRecord) -> None:
        await self.stub.GetLoanApplication(
            lending_v1_loan_application_service_pb2.GetLoanApplicationRequest(
                loan_application_id=record.lineage_edge_correlation_id,
            ),
            timeout=30,
        )


async def backfill_lineage_edge_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeApprovalService/ApproveLineageEdge and hands what it keeps to the sink of
    its kind.
    """
    reader = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)
    found = await reader.ApproveLineageEdge(
        lineage_v1_lineage_edge_approval_service_pb2.ApproveLineageEdgeRequest(lineage_edge_id="live-backfill-lineage-edge-id"),
        timeout=30,
    )
    entry = BackfillLineageEdgeIdRecord(
        correlation_id=found.result.correlation_id,
        lineage_edge_correlation_id=normalize(found.lineage_edge.correlation_id),
    )
    sinks: dict[str, BackfillLineageEdgeIdTarget] = {
        "feature-view-approval": BackfillLineageEdgeIdFeatureViewApproval(channel),
        "cash-position": BackfillLineageEdgeIdCashPosition(channel),
        "loan-application": BackfillLineageEdgeIdLoanApplication(channel),
    }
    for kind, sink in sinks.items():
        if kind != "feature-view-approval":
            continue
        await sink.forward(entry)
