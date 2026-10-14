"""Replay feature flags message: reads acme.featureflags.v1.FeatureFlagQueryService/BrowseFeatureFlags and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.billing.v1 import billing_account_query_service_pb2 as billing_v1_billing_account_query_service_pb2
from acme.billing.v1 import billing_account_query_service_pb2_grpc as billing_v1_billing_account_query_service_pb2_grpc
from acme.featureflags.v1 import feature_flag_query_service_pb2 as featureflags_v1_feature_flag_query_service_pb2
from acme.featureflags.v1 import (
    feature_flag_query_service_pb2_grpc as featureflags_v1_feature_flag_query_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_approval_service_pb2 as labeling_v1_annotation_approval_service_pb2
from acme.labeling.v1 import annotation_approval_service_pb2_grpc as labeling_v1_annotation_approval_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.media.v1 import media_pb2 as media_v1_media_pb2
from acme.ratelimiting.v1 import rate_limit_service_pb2 as ratelimiting_v1_rate_limit_service_pb2
from acme.ratelimiting.v1 import rate_limit_service_pb2_grpc as ratelimiting_v1_rate_limit_service_pb2_grpc
from acme.ratelimiting.v1 import ratelimiting_pb2 as ratelimiting_v1_ratelimiting_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayFeatureFlagsMessageRecord:
    """What replay_feature_flags_message keeps of each BrowseFeatureFlags response."""

    message: str
    correlation_id: str
    status: str


class ReplayFeatureFlagsMessageTarget(Protocol):
    """Where replay_feature_flags_message hands each record."""

    async def push(self, record: ReplayFeatureFlagsMessageRecord) -> None: ...


class ReplayFeatureFlagsMessageMediaAssetCalculation:
    """Sends records to acme.media.v1.MediaAssetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)

    async def push(self, record: ReplayFeatureFlagsMessageRecord) -> None:
        await self.stub.ExplainMediaAssetCalculation(
            media_v1_media_asset_calculation_service_pb2.ExplainMediaAssetCalculationRequest(
                media_asset=media_v1_media_pb2.MediaAsset(code=record.correlation_id, media_asset_id=record.message),
                media_asset_id=record.status,
            ),
            timeout=10,
        )


class ReplayFeatureFlagsMessageBillingAccountQuery:
    """Sends records to acme.billing.v1.BillingAccountQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = billing_v1_billing_account_query_service_pb2_grpc.BillingAccountQueryServiceStub(channel)

    @retry_transient
    async def push(self, record: ReplayFeatureFlagsMessageRecord) -> None:
        await self.stub.LookupBillingAccount(
            billing_v1_billing_account_query_service_pb2.LookupBillingAccountRequest(
                billing_account_id=record.message,
            ),
            timeout=10,
        )


class ReplayFeatureFlagsMessageAnnotationApproval:
    """Hands records to acme.labeling.v1.AnnotationApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_approval_service_pb2_grpc.AnnotationApprovalServiceStub(channel)

    @retry_transient
    async def push(self, record: ReplayFeatureFlagsMessageRecord) -> None:
        await self.stub.RejectAnnotation(
            labeling_v1_annotation_approval_service_pb2.RejectAnnotationRequest(
                details=labeling_v1_annotation_approval_service_pb2.RejectAnnotationRequest.Details(
                    approver_email=record.correlation_id,
                ),
                annotation=labeling_v1_labeling_pb2.Annotation(annotation_id=record.message),
            ),
            timeout=10,
        )


class ReplayFeatureFlagsMessageRateLimit:
    """Hands records to acme.ratelimiting.v1.RateLimitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_service_pb2_grpc.RateLimitServiceStub(channel)

    async def push(self, record: ReplayFeatureFlagsMessageRecord) -> None:
        await self.stub.CreateRateLimit(
            ratelimiting_v1_rate_limit_service_pb2.CreateRateLimitRequest(
                rate_limit=ratelimiting_v1_ratelimiting_pb2.RateLimit(
                    description=record.status,
                    rate_limit_id=record.correlation_id,
                ),
            ),
            timeout=10,
        )


async def replay_feature_flags_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.featureflags.v1.FeatureFlagQueryService/BrowseFeatureFlags and hands what it keeps to the sink of
    its kind.
    """
    upstream = featureflags_v1_feature_flag_query_service_pb2_grpc.FeatureFlagQueryServiceStub(channel)
    reply = await upstream.BrowseFeatureFlags(
        featureflags_v1_feature_flag_query_service_pb2.BrowseFeatureFlagsRequest(order_by="default-replay-feature-flags-message"),
        timeout=10,
    )
    entry = ReplayFeatureFlagsMessageRecord(
        message=reply.result.message,
        correlation_id=reply.result.correlation_id,
        status=reply.result.status,
    )
    sinks: dict[str, ReplayFeatureFlagsMessageTarget] = {
        "media-asset-calculation": ReplayFeatureFlagsMessageMediaAssetCalculation(channel),
        "billing-account-query": ReplayFeatureFlagsMessageBillingAccountQuery(channel),
        "annotation-approval": ReplayFeatureFlagsMessageAnnotationApproval(channel),
        "rate-limit": ReplayFeatureFlagsMessageRateLimit(channel),
    }
    await route_replay_feature_flags_message(entry, "annotation-approval", sinks)


async def route_replay_feature_flags_message(
    record: ReplayFeatureFlagsMessageRecord,
    kind: str,
    sinks: dict[str,
    ReplayFeatureFlagsMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].push(record)
