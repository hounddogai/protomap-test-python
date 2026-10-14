"""Replay recommendation model workflow id: reads
acme.recommendations.v1.RecommendationModelWorkflowService/RetryRecommendationModelWorkflow and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import preference_sync_service_pb2 as customers_v1_preference_sync_service_pb2
from acme.customers.v1 import preference_sync_service_pb2_grpc as customers_v1_preference_sync_service_pb2_grpc
from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2 as datasets_v1_dataset_version_calculation_service_pb2,
)
from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2_grpc as datasets_v1_dataset_version_calculation_service_pb2_grpc,
)
from acme.lineage.v1 import impact_approval_service_pb2 as lineage_v1_impact_approval_service_pb2
from acme.lineage.v1 import impact_approval_service_pb2_grpc as lineage_v1_impact_approval_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.recommendations.v1 import (
    recommendation_model_workflow_service_pb2 as recommendations_v1_recommendation_model_workflow_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_workflow_service_pb2_grpc as recommendations_v1_recommendation_model_workflow_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayRecommendationModelWorkflowIdRecord:
    """What replay_recommendation_model_workflow_id keeps of each RetryRecommendationModelWorkflow response."""

    correlation_id: str
    message: str


class ReplayRecommendationModelWorkflowIdSink(Protocol):
    """Where replay_recommendation_model_workflow_id hands each record."""

    async def apply(self, record: ReplayRecommendationModelWorkflowIdRecord) -> None: ...


class ReplayRecommendationModelWorkflowIdPreferenceSync:
    """Sends records to acme.customers.v1.PreferenceSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_sync_service_pb2_grpc.PreferenceSyncServiceStub(channel)

    @retry_transient
    async def apply(self, record: ReplayRecommendationModelWorkflowIdRecord) -> None:
        await self.stub.ResolvePreferenceConflict(
            customers_v1_preference_sync_service_pb2.ResolvePreferenceConflictRequest(
                details=customers_v1_preference_sync_service_pb2.ResolvePreferenceConflictRequest.Details(
                    resolution=record.message,
                    peer_region=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class ReplayRecommendationModelWorkflowIdImpactApproval:
    """Sends records to acme.lineage.v1.ImpactApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_approval_service_pb2_grpc.ImpactApprovalServiceStub(channel)

    async def apply(self, record: ReplayRecommendationModelWorkflowIdRecord) -> None:
        await self.stub.ApproveImpact(
            lineage_v1_impact_approval_service_pb2.ApproveImpactRequest(
                impact=lineage_v1_lineage_pb2.Impact(subject=record.correlation_id),
            ),
            timeout=30,
        )


class ReplayRecommendationModelWorkflowIdDatasetVersionCalculation:
    """Writes records to acme.datasets.v1.DatasetVersionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_calculation_service_pb2_grpc.DatasetVersionCalculationServiceStub(
            channel,
        )

    async def apply(self, record: ReplayRecommendationModelWorkflowIdRecord) -> None:
        await self.stub.CalculateDatasetVersion(
            datasets_v1_dataset_version_calculation_service_pb2.CalculateDatasetVersionRequest(
                reason=record.correlation_id,
                dataset_version_id=record.message,
            ),
            timeout=30,
        )


async def replay_recommendation_model_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.RecommendationModelWorkflowService/RetryRecommendationModelWorkflow and hands
    what it keeps to the sink of its kind.
    """
    reader = recommendations_v1_recommendation_model_workflow_service_pb2_grpc.RecommendationModelWorkflowServiceStub(
        channel,
    )
    got = await reader.RetryRecommendationModelWorkflow(
        recommendations_v1_recommendation_model_workflow_service_pb2.RetryRecommendationModelWorkflowRequest(recommendation_model_id="nightly-replay-recommendation-model-workflow-id"),
        timeout=30,
    )
    entry = ReplayRecommendationModelWorkflowIdRecord(
        correlation_id=got.result.correlation_id,
        message=got.outcome.message,
    )
    sinks: list[ReplayRecommendationModelWorkflowIdSink] = [
        ReplayRecommendationModelWorkflowIdPreferenceSync(channel),
        ReplayRecommendationModelWorkflowIdImpactApproval(channel),
        ReplayRecommendationModelWorkflowIdDatasetVersionCalculation(channel),
    ]
    await sinks[2].apply(entry)
