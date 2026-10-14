"""Copy feature views message: reads acme.featurestore.v1.FeatureViewQueryService/ResolveFeatureViews and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import (
    feature_value_approval_service_pb2 as featurestore_v1_feature_value_approval_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_approval_service_pb2_grpc as featurestore_v1_feature_value_approval_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_view_query_service_pb2 as featurestore_v1_feature_view_query_service_pb2
from acme.featurestore.v1 import (
    feature_view_query_service_pb2_grpc as featurestore_v1_feature_view_query_service_pb2_grpc,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2 as ratelimiting_v1_rate_limit_calculation_service_pb2,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2_grpc as ratelimiting_v1_rate_limit_calculation_service_pb2_grpc,
)
from acme.ratelimiting.v1 import ratelimiting_pb2 as ratelimiting_v1_ratelimiting_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyFeatureViewsMessageRecord:
    """What copy_feature_views_message keeps of each ResolveFeatureViews response."""

    message: str
    next_page_token: str
    correlation_id: str


class CopyFeatureViewsMessageSink(Protocol):
    """Where copy_feature_views_message hands each record."""

    async def push(self, record: CopyFeatureViewsMessageRecord) -> None: ...


class CopyFeatureViewsMessageFeatureValueApproval:
    """Passes records to acme.featurestore.v1.FeatureValueApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_approval_service_pb2_grpc.FeatureValueApprovalServiceStub(channel)

    @retry_transient
    async def push(self, record: CopyFeatureViewsMessageRecord) -> None:
        await self.stub.GetFeatureValueApprovalStatus(
            featurestore_v1_feature_value_approval_service_pb2.GetFeatureValueApprovalStatusRequest(
                feature_value_id=record.next_page_token,
            ),
            timeout=10,
        )


class CopyFeatureViewsMessageRateLimitCalculation:
    """Sends records to acme.ratelimiting.v1.RateLimitCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_calculation_service_pb2_grpc.RateLimitCalculationServiceStub(channel)

    async def push(self, record: CopyFeatureViewsMessageRecord) -> None:
        await self.stub.CompareRateLimitOptions(
            ratelimiting_v1_rate_limit_calculation_service_pb2.CompareRateLimitOptionsRequest(
                rate_limit=ratelimiting_v1_ratelimiting_pb2.RateLimit(
                    rate_limit_id=record.next_page_token,
                    name=record.message,
                ),
                reason=record.correlation_id,
            ),
            timeout=10,
        )


async def copy_feature_views_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewQueryService/ResolveFeatureViews and hands what it keeps to the sink of
    its kind.
    """
    reader = featurestore_v1_feature_view_query_service_pb2_grpc.FeatureViewQueryServiceStub(channel)
    reply = await reader.ResolveFeatureViews(
        featurestore_v1_feature_view_query_service_pb2.ResolveFeatureViewsRequest(),
        timeout=10,
    )
    row = CopyFeatureViewsMessageRecord(
        message=normalize(reply.result.message),
        next_page_token=reply.page_info.next_page_token,
        correlation_id=normalize(reply.result.correlation_id),
    )
    sinks: dict[str, CopyFeatureViewsMessageSink] = {
        "feature-value-approval": CopyFeatureViewsMessageFeatureValueApproval(channel),
        "rate-limit-calculation": CopyFeatureViewsMessageRateLimitCalculation(channel),
    }
    await route_copy_feature_views_message(row, "feature-value-approval", sinks)


async def route_copy_feature_views_message(
    record: CopyFeatureViewsMessageRecord,
    kind: str,
    sinks: dict[str,
    CopyFeatureViewsMessageSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].push(record)
