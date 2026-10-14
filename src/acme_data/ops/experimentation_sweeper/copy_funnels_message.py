"""Copy funnels message: reads acme.analytics.v1.FunnelQueryService/SummarizeFunnels and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_query_service_pb2 as analytics_v1_funnel_query_service_pb2
from acme.analytics.v1 import funnel_query_service_pb2_grpc as analytics_v1_funnel_query_service_pb2_grpc
from acme.anomalies.v1 import anomaly_approval_service_pb2 as anomalies_v1_anomaly_approval_service_pb2
from acme.anomalies.v1 import anomaly_approval_service_pb2_grpc as anomalies_v1_anomaly_approval_service_pb2_grpc
from acme.cart.v1 import cart_query_service_pb2 as cart_v1_cart_query_service_pb2
from acme.cart.v1 import cart_query_service_pb2_grpc as cart_v1_cart_query_service_pb2_grpc
from acme.featurestore.v1 import feature_view_service_pb2 as featurestore_v1_feature_view_service_pb2
from acme.featurestore.v1 import feature_view_service_pb2_grpc as featurestore_v1_feature_view_service_pb2_grpc
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyFunnelsMessageRecord:
    """What copy_funnels_message keeps of each SummarizeFunnels response."""

    message: str
    status: str
    download_uri: str


class CopyFunnelsMessageWriter(Protocol):
    """Where copy_funnels_message hands each record."""

    async def send(self, record: CopyFunnelsMessageRecord) -> None: ...


class CopyFunnelsMessageAnomalyApproval:
    """Hands records to acme.anomalies.v1.AnomalyApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_approval_service_pb2_grpc.AnomalyApprovalServiceStub(channel)

    async def send(self, record: CopyFunnelsMessageRecord) -> None:
        await self.stub.CommentAnomalyApproval(
            anomalies_v1_anomaly_approval_service_pb2.CommentAnomalyApprovalRequest(
                reason=record.download_uri,
                anomaly_id=record.message,
            ),
            timeout=5,
        )


class CopyFunnelsMessageCartQuery:
    """Sends records to acme.cart.v1.CartQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = cart_v1_cart_query_service_pb2_grpc.CartQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: CopyFunnelsMessageRecord) -> None:
        await self.stub.PeekCart(cart_v1_cart_query_service_pb2.PeekCartRequest(cart_id=record.download_uri), timeout=5)


class CopyFunnelsMessageFeatureView:
    """Sends records to acme.featurestore.v1.FeatureViewService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_service_pb2_grpc.FeatureViewServiceStub(channel)

    @retry_transient
    async def send(self, record: CopyFunnelsMessageRecord) -> None:
        await self.stub.CreateFeatureView(
            featurestore_v1_feature_view_service_pb2.CreateFeatureViewRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(
                    feature_view_id=record.status,
                    code=record.message,
                ),
            ),
            timeout=5,
        )


async def copy_funnels_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.FunnelQueryService/SummarizeFunnels and hands what it keeps to the sink of its kind."""
    upstream = analytics_v1_funnel_query_service_pb2_grpc.FunnelQueryServiceStub(channel)
    got = await upstream.SummarizeFunnels(
        analytics_v1_funnel_query_service_pb2.SummarizeFunnelsRequest(reason="primary-copy-funnels-message"),
        timeout=5,
    )
    record = CopyFunnelsMessageRecord(
        message=got.result.message,
        status=got.result.status,
        download_uri=got.download_uri,
    )
    sinks: dict[str, CopyFunnelsMessageWriter] = {
        "anomaly-approval": CopyFunnelsMessageAnomalyApproval(channel),
        "cart-query": CopyFunnelsMessageCartQuery(channel),
        "feature-view": CopyFunnelsMessageFeatureView(channel),
    }
    await route_copy_funnels_message(record, "cart-query", sinks)


async def route_copy_funnels_message(
    record: CopyFunnelsMessageRecord,
    kind: str,
    sinks: dict[str,
    CopyFunnelsMessageWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
