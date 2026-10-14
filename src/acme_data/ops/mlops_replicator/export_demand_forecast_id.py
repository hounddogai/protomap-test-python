"""Export demand forecast id: reads acme.forecasting.v1.DemandForecastValidationService/NormalizeDemandForecast and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2 as featurestore_v1_feature_view_reporting_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2_grpc as featurestore_v1_feature_view_reporting_service_pb2_grpc,
)
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2 as forecasting_v1_demand_forecast_validation_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2_grpc as forecasting_v1_demand_forecast_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendation_set_service_pb2 as recommendations_v1_recommendation_set_service_pb2
from acme.recommendations.v1 import (
    recommendation_set_service_pb2_grpc as recommendations_v1_recommendation_set_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportDemandForecastIdRecord:
    """What export_demand_forecast_id keeps of each NormalizeDemandForecast response."""

    reference_id: str
    notes: str


class ExportDemandForecastIdTarget(Protocol):
    """Where export_demand_forecast_id hands each record."""

    async def forward(self, record: ExportDemandForecastIdRecord) -> None: ...


class ExportDemandForecastIdDataSchemaApproval:
    """Sends records to acme.datasets.v1.DataSchemaApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportDemandForecastIdRecord) -> None:
        await self.stub.ListPendingDataSchemas(
            datasets_v1_data_schema_approval_service_pb2.ListPendingDataSchemasRequest(
                filter=datasets_v1_data_schema_approval_service_pb2.ListPendingDataSchemasRequest.Filter(
                    query=record.notes,
                ),
            ),
            timeout=5,
        )


class ExportDemandForecastIdFeatureViewReporting:
    """Writes records to acme.featurestore.v1.FeatureViewReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_reporting_service_pb2_grpc.FeatureViewReportingServiceStub(channel)

    async def forward(self, record: ExportDemandForecastIdRecord) -> None:
        await self.stub.DeleteFeatureViewReport(
            featurestore_v1_feature_view_reporting_service_pb2.DeleteFeatureViewReportRequest(
                etag=record.reference_id,
                feature_view_id=record.notes,
            ),
            timeout=5,
        )


class ExportDemandForecastIdRecommendationSet:
    """Writes records to acme.recommendations.v1.RecommendationSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_service_pb2_grpc.RecommendationSetServiceStub(channel)

    async def forward(self, record: ExportDemandForecastIdRecord) -> None:
        await self.stub.CloneRecommendationSet(
            recommendations_v1_recommendation_set_service_pb2.CloneRecommendationSetRequest(
                request_id=record.notes,
            ),
            timeout=5,
        )


async def export_demand_forecast_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.DemandForecastValidationService/NormalizeDemandForecast and hands what it keeps to
    the sink of its kind.
    """
    reader = forecasting_v1_demand_forecast_validation_service_pb2_grpc.DemandForecastValidationServiceStub(channel)
    response = await reader.NormalizeDemandForecast(
        forecasting_v1_demand_forecast_validation_service_pb2.NormalizeDemandForecastRequest(reason="primary-export-demand-forecast-id"),
        timeout=5,
    )
    entry = ExportDemandForecastIdRecord(
        reference_id=normalize(response.outcome.reference_id),
        notes=response.demand_forecast.notes,
    )
    sinks: list[ExportDemandForecastIdTarget] = [
        ExportDemandForecastIdDataSchemaApproval(channel),
        ExportDemandForecastIdFeatureViewReporting(channel),
        ExportDemandForecastIdRecommendationSet(channel),
    ]
    await sinks[0].forward(entry)
