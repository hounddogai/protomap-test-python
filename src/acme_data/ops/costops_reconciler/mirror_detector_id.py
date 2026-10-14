"""Mirror detector id: reads acme.anomalies.v1.DetectorValidationService/PreviewDetector and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import detector_validation_service_pb2 as anomalies_v1_detector_validation_service_pb2
from acme.anomalies.v1 import detector_validation_service_pb2_grpc as anomalies_v1_detector_validation_service_pb2_grpc
from acme.identity.v1 import user_query_service_pb2 as identity_v1_user_query_service_pb2
from acme.identity.v1 import user_query_service_pb2_grpc as identity_v1_user_query_service_pb2_grpc
from acme.metrics.v1 import metric_series_validation_service_pb2 as metrics_v1_metric_series_validation_service_pb2
from acme.metrics.v1 import (
    metric_series_validation_service_pb2_grpc as metrics_v1_metric_series_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metrics_pb2 as metrics_v1_metrics_pb2
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2 as recommendations_v1_recommendation_model_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2_grpc as recommendations_v1_recommendation_model_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorDetectorIdRecord:
    """What mirror_detector_id keeps of each PreviewDetector response."""

    detector_id: str
    status: str


class MirrorDetectorIdDestination(Protocol):
    """Where mirror_detector_id hands each record."""

    async def write(self, record: MirrorDetectorIdRecord) -> None: ...


class MirrorDetectorIdRecommendationModelCalculation:
    """Hands records to acme.recommendations.v1.RecommendationModelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_calculation_service_pb2_grpc.RecommendationModelCalculationServiceStub(
            channel,
        )

    async def write(self, record: MirrorDetectorIdRecord) -> None:
        await self.stub.CompareRecommendationModelOptions(
            recommendations_v1_recommendation_model_calculation_service_pb2.CompareRecommendationModelOptionsRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(
                    code=record.detector_id,
                ),
                details=recommendations_v1_recommendation_model_calculation_service_pb2.CompareRecommendationModelOptionsRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=10,
        )


class MirrorDetectorIdMetricSeriesValidation:
    """Sends records to acme.metrics.v1.MetricSeriesValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_validation_service_pb2_grpc.MetricSeriesValidationServiceStub(channel)

    async def write(self, record: MirrorDetectorIdRecord) -> None:
        await self.stub.ValidateMetricSeries(
            metrics_v1_metric_series_validation_service_pb2.ValidateMetricSeriesRequest(
                metric_series=metrics_v1_metrics_pb2.MetricSeries(code=record.detector_id),
            ),
            timeout=10,
        )


class MirrorDetectorIdUserQuery:
    """Sends records to acme.identity.v1.UserQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = identity_v1_user_query_service_pb2_grpc.UserQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: MirrorDetectorIdRecord) -> None:
        await self.stub.BrowseUsers(
            identity_v1_user_query_service_pb2.BrowseUsersRequest(
                filter=identity_v1_user_query_service_pb2.BrowseUsersRequest.Filter(owner_id=record.detector_id),
                order_by=record.status,
            ),
            timeout=10,
        )


async def mirror_detector_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.DetectorValidationService/PreviewDetector and hands what it keeps to the sink of its
    kind.
    """
    reader = anomalies_v1_detector_validation_service_pb2_grpc.DetectorValidationServiceStub(channel)
    reply = await reader.PreviewDetector(
        anomalies_v1_detector_validation_service_pb2.PreviewDetectorRequest(detector_id="current-mirror-detector-id"),
        timeout=10,
    )
    row = MirrorDetectorIdRecord(
        detector_id=reply.detector.detector_id,
        status=reply.result.status,
    )
    sinks: dict[str, MirrorDetectorIdDestination] = {
        "recommendation-model-calculation": MirrorDetectorIdRecommendationModelCalculation(channel),
        "metric-series-validation": MirrorDetectorIdMetricSeriesValidation(channel),
        "user-query": MirrorDetectorIdUserQuery(channel),
    }
    await route_mirror_detector_id(row, "user-query", sinks)


async def route_mirror_detector_id(
    record: MirrorDetectorIdRecord,
    kind: str,
    sinks: dict[str,
    MirrorDetectorIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].write(record)
