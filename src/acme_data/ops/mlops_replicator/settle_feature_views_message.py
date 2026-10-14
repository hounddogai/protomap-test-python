"""Settle feature views message: reads acme.featurestore.v1.FeatureViewSyncService/ReconcileFeatureViews and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.authorization.v1 import access_policy_query_service_pb2 as authorization_v1_access_policy_query_service_pb2
from acme.authorization.v1 import (
    access_policy_query_service_pb2_grpc as authorization_v1_access_policy_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.featurestore.v1 import feature_view_approval_service_pb2 as featurestore_v1_feature_view_approval_service_pb2
from acme.featurestore.v1 import (
    feature_view_approval_service_pb2_grpc as featurestore_v1_feature_view_approval_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_view_sync_service_pb2 as featurestore_v1_feature_view_sync_service_pb2
from acme.featurestore.v1 import (
    feature_view_sync_service_pb2_grpc as featurestore_v1_feature_view_sync_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.lineage.v1 import lineage_edge_reporting_service_pb2 as lineage_v1_lineage_edge_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_edge_reporting_service_pb2_grpc as lineage_v1_lineage_edge_reporting_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SettleFeatureViewsMessageRecord:
    """What settle_feature_views_message keeps of each ReconcileFeatureViews response."""

    message: str
    correlation_id: str
    name: str


class SettleFeatureViewsMessageTarget(Protocol):
    """Where settle_feature_views_message hands each record."""

    async def forward(self, record: SettleFeatureViewsMessageRecord) -> None: ...


class SettleFeatureViewsMessageAccessPolicyQuery:
    """Passes records to acme.authorization.v1.AccessPolicyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = authorization_v1_access_policy_query_service_pb2_grpc.AccessPolicyQueryServiceStub(channel)

    async def forward(self, record: SettleFeatureViewsMessageRecord) -> None:
        await self.stub.BrowseAccessPolicies(
            authorization_v1_access_policy_query_service_pb2.BrowseAccessPoliciesRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.name),
                order_by=record.message,
            ),
            timeout=5,
        )


class SettleFeatureViewsMessageLineageEdgeReporting:
    """Sends records to acme.lineage.v1.LineageEdgeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_reporting_service_pb2_grpc.LineageEdgeReportingServiceStub(channel)

    async def forward(self, record: SettleFeatureViewsMessageRecord) -> None:
        await self.stub.DeleteLineageEdgeReport(
            lineage_v1_lineage_edge_reporting_service_pb2.DeleteLineageEdgeReportRequest(
                lineage_edge_id=record.message,
            ),
            timeout=5,
        )


class SettleFeatureViewsMessageFeatureViewApproval:
    """Hands records to acme.featurestore.v1.FeatureViewApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_approval_service_pb2_grpc.FeatureViewApprovalServiceStub(channel)

    async def forward(self, record: SettleFeatureViewsMessageRecord) -> None:
        await self.stub.ApproveFeatureView(
            featurestore_v1_feature_view_approval_service_pb2.ApproveFeatureViewRequest(
                details=featurestore_v1_feature_view_approval_service_pb2.ApproveFeatureViewRequest.Details(
                    comment=record.message,
                ),
                reason=record.correlation_id,
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(code=record.name),
            ),
            timeout=5,
        )


async def settle_feature_views_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewSyncService/ReconcileFeatureViews and hands what it keeps to the sink
    of its kind.
    """
    upstream = featurestore_v1_feature_view_sync_service_pb2_grpc.FeatureViewSyncServiceStub(channel)
    reply = await upstream.ReconcileFeatureViews(
        featurestore_v1_feature_view_sync_service_pb2.ReconcileFeatureViewsRequest(reason="current-settle-feature-views-message"),
        timeout=5,
    )
    row = SettleFeatureViewsMessageRecord(
        message=reply.outcome.message,
        correlation_id=normalize(reply.result.correlation_id),
        name=reply.feature_view.name,
    )
    sinks: dict[str, SettleFeatureViewsMessageTarget] = {
        "access-policy-query": SettleFeatureViewsMessageAccessPolicyQuery(channel),
        "lineage-edge-reporting": SettleFeatureViewsMessageLineageEdgeReporting(channel),
        "feature-view-approval": SettleFeatureViewsMessageFeatureViewApproval(channel),
    }
    await route_settle_feature_views_message(row, "access-policy-query", sinks)


async def route_settle_feature_views_message(
    record: SettleFeatureViewsMessageRecord,
    kind: str,
    sinks: dict[str,
    SettleFeatureViewsMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].forward(record)
