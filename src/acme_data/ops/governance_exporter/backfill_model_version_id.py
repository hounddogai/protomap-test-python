"""Backfill model version id: reads acme.modelregistry.v1.ModelVersionCalculationService/CalculateModelVersion and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.authorization.v1 import (
    access_policy_validation_service_pb2 as authorization_v1_access_policy_validation_service_pb2,
)
from acme.authorization.v1 import (
    access_policy_validation_service_pb2_grpc as authorization_v1_access_policy_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2 as forecasting_v1_forecast_model_validation_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2_grpc as forecasting_v1_forecast_model_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_calculation_service_pb2 as modelregistry_v1_model_version_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_calculation_service_pb2_grpc as modelregistry_v1_model_version_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_import_service_pb2 as pipelines_v1_pipeline_run_import_service_pb2
from acme.pipelines.v1 import pipeline_run_import_service_pb2_grpc as pipelines_v1_pipeline_run_import_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillModelVersionIdRecord:
    """What backfill_model_version_id keeps of each CalculateModelVersion response."""

    model_version_id: str
    currency_code: str


class BackfillModelVersionIdDestination(Protocol):
    """Where backfill_model_version_id hands each record."""

    async def forward(self, record: BackfillModelVersionIdRecord) -> None: ...


class BackfillModelVersionIdForecastModelValidation:
    """Writes records to acme.forecasting.v1.ForecastModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_validation_service_pb2_grpc.ForecastModelValidationServiceStub(
            channel,
        )

    @retry_transient
    async def forward(self, record: BackfillModelVersionIdRecord) -> None:
        await self.stub.ValidateForecastModel(
            forecasting_v1_forecast_model_validation_service_pb2.ValidateForecastModelRequest(
                reason=record.model_version_id,
            ),
            timeout=30,
        )


class BackfillModelVersionIdPipelineRunImport:
    """Sends records to acme.pipelines.v1.PipelineRunImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_import_service_pb2_grpc.PipelineRunImportServiceStub(channel)

    async def forward(self, record: BackfillModelVersionIdRecord) -> None:
        await self.stub.ValidatePipelineRunImport(
            pipelines_v1_pipeline_run_import_service_pb2.ValidatePipelineRunImportRequest(
                pipeline_run_id=record.currency_code,
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(pipeline_run_id=record.model_version_id),
            ),
            timeout=30,
        )


class BackfillModelVersionIdAccessPolicyValidation:
    """Sends records to acme.authorization.v1.AccessPolicyValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = authorization_v1_access_policy_validation_service_pb2_grpc.AccessPolicyValidationServiceStub(
            channel,
        )

    async def forward(self, record: BackfillModelVersionIdRecord) -> None:
        await self.stub.LintAccessPolicies(
            authorization_v1_access_policy_validation_service_pb2.LintAccessPoliciesRequest(
                details=authorization_v1_access_policy_validation_service_pb2.LintAccessPoliciesRequest.Details(
                    locale=record.model_version_id,
                ),
            ),
            timeout=30,
        )


async def backfill_model_version_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionCalculationService/CalculateModelVersion and hands what it keeps to
    the sink of its kind.
    """
    source = modelregistry_v1_model_version_calculation_service_pb2_grpc.ModelVersionCalculationServiceStub(channel)
    response = await source.CalculateModelVersion(
        modelregistry_v1_model_version_calculation_service_pb2.CalculateModelVersionRequest(reason="current-backfill-model-version-id"),
        timeout=30,
    )
    item = BackfillModelVersionIdRecord(
        model_version_id=response.model_version.model_version_id,
        currency_code=response.breakdown.currency_code,
    )
    for sink in (
        BackfillModelVersionIdForecastModelValidation(channel),
        BackfillModelVersionIdPipelineRunImport(channel),
        BackfillModelVersionIdAccessPolicyValidation(channel),
    ):
        await sink.forward(item)
