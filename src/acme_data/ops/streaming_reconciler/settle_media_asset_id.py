"""Settle media asset id: reads acme.media.v1.MediaAssetCalculationService/QuoteMediaAsset and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.careplans.v1 import care_plan_calculation_service_pb2 as careplans_v1_care_plan_calculation_service_pb2
from acme.careplans.v1 import (
    care_plan_calculation_service_pb2_grpc as careplans_v1_care_plan_calculation_service_pb2_grpc,
)
from acme.careplans.v1 import careplans_pb2 as careplans_v1_careplans_pb2
from acme.compliance.v1 import (
    compliance_case_calculation_service_pb2 as compliance_v1_compliance_case_calculation_service_pb2,
)
from acme.compliance.v1 import (
    compliance_case_calculation_service_pb2_grpc as compliance_v1_compliance_case_calculation_service_pb2_grpc,
)
from acme.compliance.v1 import compliance_pb2 as compliance_v1_compliance_pb2
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2 as featurestore_v1_feature_view_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2_grpc as featurestore_v1_feature_view_lifecycle_service_pb2_grpc,
)
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.recommendations.v1 import (
    interaction_approval_service_pb2 as recommendations_v1_interaction_approval_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2_grpc as recommendations_v1_interaction_approval_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettleMediaAssetIdRecord:
    """What settle_media_asset_id keeps of each QuoteMediaAsset response."""

    media_asset_id: str
    name: str
    status: str


class SettleMediaAssetIdDestination(Protocol):
    """Where settle_media_asset_id hands each record."""

    async def deliver(self, record: SettleMediaAssetIdRecord) -> None: ...


class SettleMediaAssetIdCarePlanCalculation:
    """Hands records to acme.careplans.v1.CarePlanCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_calculation_service_pb2_grpc.CarePlanCalculationServiceStub(channel)

    async def deliver(self, record: SettleMediaAssetIdRecord) -> None:
        await self.stub.RecalculateCarePlans(
            careplans_v1_care_plan_calculation_service_pb2.RecalculateCarePlansRequest(
                care_plan=careplans_v1_careplans_pb2.CarePlan(care_plan_id=record.media_asset_id),
                care_plan_id=record.status,
                reason=record.name,
            ),
            timeout=5,
        )


class SettleMediaAssetIdFeatureViewLifecycle:
    """Sends records to acme.featurestore.v1.FeatureViewLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_lifecycle_service_pb2_grpc.FeatureViewLifecycleServiceStub(channel)

    async def deliver(self, record: SettleMediaAssetIdRecord) -> None:
        await self.stub.TerminateFeatureView(
            featurestore_v1_feature_view_lifecycle_service_pb2.TerminateFeatureViewRequest(
                feature_view_id=record.name,
                reason=record.media_asset_id,
            ),
            timeout=5,
        )


class SettleMediaAssetIdComplianceCaseCalculation:
    """Passes records to acme.compliance.v1.ComplianceCaseCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = compliance_v1_compliance_case_calculation_service_pb2_grpc.ComplianceCaseCalculationServiceStub(
            channel,
        )

    async def deliver(self, record: SettleMediaAssetIdRecord) -> None:
        await self.stub.QuoteComplianceCase(
            compliance_v1_compliance_case_calculation_service_pb2.QuoteComplianceCaseRequest(
                compliance_case=compliance_v1_compliance_pb2.ComplianceCase(compliance_case_id=record.name),
                reason=record.status,
                compliance_case_id=record.media_asset_id,
            ),
            timeout=5,
        )


class SettleMediaAssetIdInteractionApproval:
    """Hands records to acme.recommendations.v1.InteractionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_approval_service_pb2_grpc.InteractionApprovalServiceStub(channel)

    @retry_transient
    async def deliver(self, record: SettleMediaAssetIdRecord) -> None:
        await self.stub.SubmitInteraction(
            recommendations_v1_interaction_approval_service_pb2.SubmitInteractionRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(
                    interaction_id=record.status,
                    source=record.name,
                ),
                details=recommendations_v1_interaction_approval_service_pb2.SubmitInteractionRequest.Details(
                    comment=record.media_asset_id,
                ),
            ),
            timeout=5,
        )


class SettleMediaAssetIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: SettleMediaAssetIdRecord) -> None:
        log.info("no sink for record %s", record.media_asset_id)


async def settle_media_asset_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.media.v1.MediaAssetCalculationService/QuoteMediaAsset and hands what it keeps to the sink of its
    kind.
    """
    reader = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)
    response = await reader.QuoteMediaAsset(
        media_v1_media_asset_calculation_service_pb2.QuoteMediaAssetRequest(reason="current-settle-media-asset-id"),
        timeout=5,
    )
    row = SettleMediaAssetIdRecord(
        media_asset_id=response.media_asset.media_asset_id,
        name=response.media_asset.name,
        status=response.result.status,
    )
    await dispatch_settle_media_asset_id(channel, "care-plan-calculation", row)


async def dispatch_settle_media_asset_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: SettleMediaAssetIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = SettleMediaAssetIdLogOnly().deliver
    if kind == "care-plan-calculation":
        write = SettleMediaAssetIdCarePlanCalculation(channel).deliver
    elif kind == "feature-view-lifecycle":
        write = SettleMediaAssetIdFeatureViewLifecycle(channel).deliver
    elif kind == "compliance-case-calculation":
        write = SettleMediaAssetIdComplianceCaseCalculation(channel).deliver
    elif kind == "interaction-approval":
        write = SettleMediaAssetIdInteractionApproval(channel).deliver
    await write(record)
