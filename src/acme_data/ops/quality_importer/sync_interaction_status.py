"""Sync interaction status: reads acme.recommendations.v1.InteractionApprovalService/RecallInteraction and hands
what it keeps to acme.featureflags.v1.FeatureFlagValidationService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2 as featureflags_v1_feature_flag_validation_service_pb2,
)
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2_grpc as featureflags_v1_feature_flag_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2 as recommendations_v1_interaction_approval_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2_grpc as recommendations_v1_interaction_approval_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SyncInteractionStatusRecord:
    """What sync_interaction_status keeps of each RecallInteraction response."""

    status: str
    interaction_id: str
    correlation_id: str
    message: str


class SyncInteractionStatusFeatureFlagValidation:
    """Sends records to acme.featureflags.v1.FeatureFlagValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_validation_service_pb2_grpc.FeatureFlagValidationServiceStub(channel)

    async def forward(self, record: SyncInteractionStatusRecord) -> None:
        await self.stub.ValidateFeatureFlag(
            featureflags_v1_feature_flag_validation_service_pb2.ValidateFeatureFlagRequest(
                feature_flag_id=record.status,
                details=featureflags_v1_feature_flag_validation_service_pb2.ValidateFeatureFlagRequest.Details(
                    locale=record.correlation_id,
                ),
            ),
            timeout=5,
        )


async def sync_interaction_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.InteractionApprovalService/RecallInteraction and hands what it keeps to
    acme.featureflags.v1.FeatureFlagValidationService.
    """
    upstream = recommendations_v1_interaction_approval_service_pb2_grpc.InteractionApprovalServiceStub(channel)
    got = await upstream.RecallInteraction(
        recommendations_v1_interaction_approval_service_pb2.RecallInteractionRequest(reason="live-sync-interaction-status"),
        timeout=5,
    )
    row = SyncInteractionStatusRecord(
        status=got.outcome.status,
        interaction_id=got.interaction.interaction_id,
        correlation_id=normalize(got.result.correlation_id),
        message=got.outcome.message,
    )
    await SyncInteractionStatusFeatureFlagValidation(channel).forward(row)
