"""Carry dataset version id: reads acme.datasets.v1.DatasetVersionValidationService/NormalizeDatasetVersion and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import (
    dataset_version_validation_service_pb2 as datasets_v1_dataset_version_validation_service_pb2,
)
from acme.datasets.v1 import (
    dataset_version_validation_service_pb2_grpc as datasets_v1_dataset_version_validation_service_pb2_grpc,
)
from acme.documents.v1 import document_query_service_pb2 as documents_v1_document_query_service_pb2
from acme.documents.v1 import document_query_service_pb2_grpc as documents_v1_document_query_service_pb2_grpc
from acme.forecasting.v1 import demand_forecast_service_pb2 as forecasting_v1_demand_forecast_service_pb2
from acme.forecasting.v1 import demand_forecast_service_pb2_grpc as forecasting_v1_demand_forecast_service_pb2_grpc
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2 as forecasting_v1_forecast_model_validation_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2_grpc as forecasting_v1_forecast_model_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryDatasetVersionIdRecord:
    """What carry_dataset_version_id keeps of each NormalizeDatasetVersion response."""

    dataset_version_id: str
    status: str


class CarryDatasetVersionIdSink(Protocol):
    """Where carry_dataset_version_id hands each record."""

    async def write(self, record: CarryDatasetVersionIdRecord) -> None: ...


class CarryDatasetVersionIdForecastModelValidation:
    """Hands records to acme.forecasting.v1.ForecastModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_validation_service_pb2_grpc.ForecastModelValidationServiceStub(
            channel,
        )

    @retry_transient
    async def write(self, record: CarryDatasetVersionIdRecord) -> None:
        await self.stub.CheckForecastModelEligibility(
            forecasting_v1_forecast_model_validation_service_pb2.CheckForecastModelEligibilityRequest(
                forecast_model=forecasting_v1_forecasting_pb2.ForecastModel(
                    code=record.dataset_version_id,
                    name=record.status,
                ),
            ),
            timeout=10,
        )


class CarryDatasetVersionIdDocumentQuery:
    """Passes records to acme.documents.v1.DocumentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_query_service_pb2_grpc.DocumentQueryServiceStub(channel)

    async def write(self, record: CarryDatasetVersionIdRecord) -> None:
        await self.stub.FindDocuments(
            documents_v1_document_query_service_pb2.FindDocumentsRequest(
                order_by=record.status,
            ),
            timeout=10,
        )


class CarryDatasetVersionIdDemandForecast:
    """Passes records to acme.forecasting.v1.DemandForecastService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_service_pb2_grpc.DemandForecastServiceStub(channel)

    @retry_transient
    async def write(self, record: CarryDatasetVersionIdRecord) -> None:
        await self.stub.CloneDemandForecast(
            forecasting_v1_demand_forecast_service_pb2.CloneDemandForecastRequest(
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(
                    notes=record.status,
                    number=record.dataset_version_id,
                ),
            ),
            timeout=10,
        )


async def carry_dataset_version_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetVersionValidationService/NormalizeDatasetVersion and hands what it keeps to the
    sink of its kind.
    """
    upstream = datasets_v1_dataset_version_validation_service_pb2_grpc.DatasetVersionValidationServiceStub(channel)
    found = await upstream.NormalizeDatasetVersion(
        datasets_v1_dataset_version_validation_service_pb2.NormalizeDatasetVersionRequest(dataset_version_id="nightly-carry-dataset-version-id"),
        timeout=10,
    )
    entry = CarryDatasetVersionIdRecord(
        dataset_version_id=found.dataset_version.dataset_version_id,
        status=found.result.status,
    )
    sinks: dict[str, CarryDatasetVersionIdSink] = {
        "forecast-model-validation": CarryDatasetVersionIdForecastModelValidation(channel),
        "document-query": CarryDatasetVersionIdDocumentQuery(channel),
        "demand-forecast": CarryDatasetVersionIdDemandForecast(channel),
    }
    await route_carry_dataset_version_id(entry, "document-query", sinks)


async def route_carry_dataset_version_id(
    record: CarryDatasetVersionIdRecord,
    kind: str,
    sinks: dict[str,
    CarryDatasetVersionIdSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.write(record)
