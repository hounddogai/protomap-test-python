"""Replay feature view sync state id: reads acme.featurestore.v1.FeatureViewSyncService/GetFeatureViewSyncState and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import notebook_query_service_pb2 as datahub_v1_notebook_query_service_pb2
from acme.datahub.v1 import notebook_query_service_pb2_grpc as datahub_v1_notebook_query_service_pb2_grpc
from acme.featurestore.v1 import feature_view_sync_service_pb2 as featurestore_v1_feature_view_sync_service_pb2
from acme.featurestore.v1 import (
    feature_view_sync_service_pb2_grpc as featurestore_v1_feature_view_sync_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_reporting_service_pb2 as modelregistry_v1_model_version_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_reporting_service_pb2_grpc as modelregistry_v1_model_version_reporting_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2 as recommendations_v1_recommendation_model_validation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2_grpc as recommendations_v1_recommendation_model_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2


@dataclass(frozen=True)
class ReplayFeatureViewSyncStateIdRecord:
    """What replay_feature_view_sync_state_id keeps of each GetFeatureViewSyncState response."""

    correlation_id: str
    feature_view_id: str


class ReplayFeatureViewSyncStateIdTarget(Protocol):
    """Where replay_feature_view_sync_state_id hands each record."""

    async def forward(self, record: ReplayFeatureViewSyncStateIdRecord) -> None: ...


class ReplayFeatureViewSyncStateIdRecommendationModelValidation:
    """Sends records to acme.recommendations.v1.RecommendationModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_validation_service_pb2_grpc.RecommendationModelValidationServiceStub(
            channel,
        )

    async def forward(self, record: ReplayFeatureViewSyncStateIdRecord) -> None:
        await self.stub.ExplainRecommendationModelDecision(
            recommendations_v1_recommendation_model_validation_service_pb2.ExplainRecommendationModelDecisionRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(
                    name=record.feature_view_id,
                ),
            ),
            timeout=30,
        )


class ReplayFeatureViewSyncStateIdModelVersionReporting:
    """Sends records to acme.modelregistry.v1.ModelVersionReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_reporting_service_pb2_grpc.ModelVersionReportingServiceStub(channel)

    async def forward(self, record: ReplayFeatureViewSyncStateIdRecord) -> None:
        await self.stub.ListModelVersionReports(
            modelregistry_v1_model_version_reporting_service_pb2.ListModelVersionReportsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
                filter=modelregistry_v1_model_version_reporting_service_pb2.ListModelVersionReportsRequest.Filter(
                    region=record.feature_view_id,
                ),
            ),
            timeout=30,
        )


class ReplayFeatureViewSyncStateIdNotebookQuery:
    """Writes records to acme.datahub.v1.NotebookQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_query_service_pb2_grpc.NotebookQueryServiceStub(channel)

    async def forward(self, record: ReplayFeatureViewSyncStateIdRecord) -> None:
        await self.stub.SuggestNotebooks(
            datahub_v1_notebook_query_service_pb2.SuggestNotebooksRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.feature_view_id),
            ),
            timeout=30,
        )


async def replay_feature_view_sync_state_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewSyncService/GetFeatureViewSyncState and hands what it keeps to the sink
    of its kind.
    """
    reader = featurestore_v1_feature_view_sync_service_pb2_grpc.FeatureViewSyncServiceStub(channel)
    response = await reader.GetFeatureViewSyncState(
        featurestore_v1_feature_view_sync_service_pb2.GetFeatureViewSyncStateRequest(feature_view_id="primary-replay-feature-view-sync-state-id"),
        timeout=30,
    )
    record = ReplayFeatureViewSyncStateIdRecord(
        correlation_id=response.result.correlation_id,
        feature_view_id=response.feature_view.feature_view_id,
    )
    sinks: dict[str, ReplayFeatureViewSyncStateIdTarget] = {
        "recommendation-model-validation": ReplayFeatureViewSyncStateIdRecommendationModelValidation(channel),
        "model-version-reporting": ReplayFeatureViewSyncStateIdModelVersionReporting(channel),
        "notebook-query": ReplayFeatureViewSyncStateIdNotebookQuery(channel),
    }
    await route_replay_feature_view_sync_state_id(record, "model-version-reporting", sinks)


async def route_replay_feature_view_sync_state_id(
    record: ReplayFeatureViewSyncStateIdRecord,
    kind: str,
    sinks: dict[str,
    ReplayFeatureViewSyncStateIdTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
