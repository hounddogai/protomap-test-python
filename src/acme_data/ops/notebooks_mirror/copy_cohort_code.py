"""Copy cohort code: reads acme.analytics.v1.CohortCalculationService/SimulateCohort and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_calculation_service_pb2 as analytics_v1_cohort_calculation_service_pb2
from acme.analytics.v1 import cohort_calculation_service_pb2_grpc as analytics_v1_cohort_calculation_service_pb2_grpc
from acme.featurestore.v1 import feature_view_sync_service_pb2 as featurestore_v1_feature_view_sync_service_pb2
from acme.featurestore.v1 import (
    feature_view_sync_service_pb2_grpc as featurestore_v1_feature_view_sync_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.lineage.v1 import impact_approval_service_pb2 as lineage_v1_impact_approval_service_pb2
from acme.lineage.v1 import impact_approval_service_pb2_grpc as lineage_v1_impact_approval_service_pb2_grpc
from acme.onboarding.v1 import onboarding_pb2 as onboarding_v1_onboarding_pb2
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2 as onboarding_v1_onboarding_plan_calculation_service_pb2,
)
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2_grpc as onboarding_v1_onboarding_plan_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyCohortCodeRecord:
    """What copy_cohort_code keeps of each SimulateCohort response."""

    currency_code: str
    description: str
    status: str


class CopyCohortCodeTarget(Protocol):
    """Where copy_cohort_code hands each record."""

    async def apply(self, record: CopyCohortCodeRecord) -> None: ...


class CopyCohortCodeImpactApproval:
    """Writes records to acme.lineage.v1.ImpactApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_approval_service_pb2_grpc.ImpactApprovalServiceStub(channel)

    async def apply(self, record: CopyCohortCodeRecord) -> None:
        await self.stub.GetImpactApprovalStatus(
            lineage_v1_impact_approval_service_pb2.GetImpactApprovalStatusRequest(
                impact_id=record.currency_code,
            ),
            timeout=15,
        )


class CopyCohortCodeFeatureViewSync:
    """Writes records to acme.featurestore.v1.FeatureViewSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_sync_service_pb2_grpc.FeatureViewSyncServiceStub(channel)

    async def apply(self, record: CopyCohortCodeRecord) -> None:
        await self.stub.ReconcileFeatureViews(
            featurestore_v1_feature_view_sync_service_pb2.ReconcileFeatureViewsRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(code=record.currency_code),
                details=featurestore_v1_feature_view_sync_service_pb2.ReconcileFeatureViewsRequest.Details(
                    resolution=record.status,
                ),
                feature_view_id=record.description,
            ),
            timeout=15,
        )


class CopyCohortCodeOnboardingPlanCalculation:
    """Passes records to acme.onboarding.v1.OnboardingPlanCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = onboarding_v1_onboarding_plan_calculation_service_pb2_grpc.OnboardingPlanCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: CopyCohortCodeRecord) -> None:
        await self.stub.CompareOnboardingPlanOptions(
            onboarding_v1_onboarding_plan_calculation_service_pb2.CompareOnboardingPlanOptionsRequest(
                reason=record.status,
                onboarding_plan_id=record.currency_code,
                onboarding_plan=onboarding_v1_onboarding_pb2.OnboardingPlan(number=record.description),
            ),
            timeout=15,
        )


async def copy_cohort_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.CohortCalculationService/SimulateCohort and hands what it keeps to the sink of its
    kind.
    """
    reader = analytics_v1_cohort_calculation_service_pb2_grpc.CohortCalculationServiceStub(channel)
    found = await reader.SimulateCohort(
        analytics_v1_cohort_calculation_service_pb2.SimulateCohortRequest(cohort_id="primary-copy-cohort-code"),
        timeout=15,
    )
    record = CopyCohortCodeRecord(
        currency_code=normalize(found.breakdown.currency_code),
        description=normalize(found.cohort.description),
        status=found.result.status,
    )
    sinks: dict[str, CopyCohortCodeTarget] = {
        "impact-approval": CopyCohortCodeImpactApproval(channel),
        "feature-view-sync": CopyCohortCodeFeatureViewSync(channel),
        "onboarding-plan-calculation": CopyCohortCodeOnboardingPlanCalculation(channel),
    }
    await route_copy_cohort_code(record, "onboarding-plan-calculation", sinks)


async def route_copy_cohort_code(
    record: CopyCohortCodeRecord,
    kind: str,
    sinks: dict[str,
    CopyCohortCodeTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.apply(record)
