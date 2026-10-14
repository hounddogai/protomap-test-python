"""Mirror deployment conflict status: reads acme.modelregistry.v1.DeploymentSyncService/ResolveDeploymentConflict
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import detector_approval_service_pb2 as anomalies_v1_detector_approval_service_pb2
from acme.anomalies.v1 import detector_approval_service_pb2_grpc as anomalies_v1_detector_approval_service_pb2_grpc
from acme.customers.v1 import household_query_service_pb2 as customers_v1_household_query_service_pb2
from acme.customers.v1 import household_query_service_pb2_grpc as customers_v1_household_query_service_pb2_grpc
from acme.modelregistry.v1 import deployment_sync_service_pb2 as modelregistry_v1_deployment_sync_service_pb2
from acme.modelregistry.v1 import deployment_sync_service_pb2_grpc as modelregistry_v1_deployment_sync_service_pb2_grpc
from acme.promotions.v1 import promotion_calculation_service_pb2 as promotions_v1_promotion_calculation_service_pb2
from acme.promotions.v1 import (
    promotion_calculation_service_pb2_grpc as promotions_v1_promotion_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2 as recommendations_v1_interaction_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2_grpc as recommendations_v1_interaction_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorDeploymentConflictStatusRecord:
    """What mirror_deployment_conflict_status keeps of each ResolveDeploymentConflict response."""

    status: str
    deployment_id: str
    correlation_id: str
    message: str


class MirrorDeploymentConflictStatusWriter(Protocol):
    """Where mirror_deployment_conflict_status hands each record."""

    async def forward(self, record: MirrorDeploymentConflictStatusRecord) -> None: ...


class MirrorDeploymentConflictStatusInteractionCalculation:
    """Writes records to acme.recommendations.v1.InteractionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_calculation_service_pb2_grpc.InteractionCalculationServiceStub(
            channel,
        )

    async def forward(self, record: MirrorDeploymentConflictStatusRecord) -> None:
        await self.stub.CalculateInteraction(
            recommendations_v1_interaction_calculation_service_pb2.CalculateInteractionRequest(
                interaction_id=record.deployment_id,
                reason=record.correlation_id,
                interaction=recommendations_v1_recommendations_pb2.Interaction(interaction_id=record.message),
            ),
            timeout=5,
        )


class MirrorDeploymentConflictStatusHouseholdQuery:
    """Passes records to acme.customers.v1.HouseholdQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_query_service_pb2_grpc.HouseholdQueryServiceStub(channel)

    async def forward(self, record: MirrorDeploymentConflictStatusRecord) -> None:
        await self.stub.LookupHousehold(
            customers_v1_household_query_service_pb2.LookupHouseholdRequest(
                household_id=record.message,
            ),
            timeout=5,
        )


class MirrorDeploymentConflictStatusPromotionCalculation:
    """Writes records to acme.promotions.v1.PromotionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = promotions_v1_promotion_calculation_service_pb2_grpc.PromotionCalculationServiceStub(channel)

    async def forward(self, record: MirrorDeploymentConflictStatusRecord) -> None:
        await self.stub.RecalculatePromotions(
            promotions_v1_promotion_calculation_service_pb2.RecalculatePromotionsRequest(
                promotion_id=record.deployment_id,
            ),
            timeout=5,
        )


class MirrorDeploymentConflictStatusDetectorApproval:
    """Writes records to acme.anomalies.v1.DetectorApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_approval_service_pb2_grpc.DetectorApprovalServiceStub(channel)

    async def forward(self, record: MirrorDeploymentConflictStatusRecord) -> None:
        await self.stub.ApproveDetector(
            anomalies_v1_detector_approval_service_pb2.ApproveDetectorRequest(
                reason=record.status,
            ),
            timeout=5,
        )


class MirrorDeploymentConflictStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: MirrorDeploymentConflictStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def mirror_deployment_conflict_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentSyncService/ResolveDeploymentConflict and hands what it keeps to the
    sink of its kind.
    """
    origin = modelregistry_v1_deployment_sync_service_pb2_grpc.DeploymentSyncServiceStub(channel)
    got = await origin.ResolveDeploymentConflict(
        modelregistry_v1_deployment_sync_service_pb2.ResolveDeploymentConflictRequest(deployment_id="nightly-mirror-deployment-conflict-status"),
        timeout=5,
    )
    record = MirrorDeploymentConflictStatusRecord(
        status=got.result.status,
        deployment_id=got.deployment.deployment_id,
        correlation_id=got.result.correlation_id,
        message=got.outcome.message,
    )
    await deliver_mirror_deployment_conflict_status(channel, "household-query", record)


async def deliver_mirror_deployment_conflict_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorDeploymentConflictStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: MirrorDeploymentConflictStatusWriter
    match kind:
        case "interaction-calculation":
            sink = MirrorDeploymentConflictStatusInteractionCalculation(channel)
        case "household-query":
            sink = MirrorDeploymentConflictStatusHouseholdQuery(channel)
        case "promotion-calculation":
            sink = MirrorDeploymentConflictStatusPromotionCalculation(channel)
        case "detector-approval":
            sink = MirrorDeploymentConflictStatusDetectorApproval(channel)
        case _:
            sink = MirrorDeploymentConflictStatusLogOnly()
    await sink.forward(record)
