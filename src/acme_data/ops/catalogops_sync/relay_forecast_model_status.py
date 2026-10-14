"""Relay forecast model status: reads acme.forecasting.v1.ForecastModelValidationService/NormalizeForecastModel and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2 as featureflags_v1_feature_flag_validation_service_pb2,
)
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2_grpc as featureflags_v1_feature_flag_validation_service_pb2_grpc,
)
from acme.featureflags.v1 import featureflags_pb2 as featureflags_v1_featureflags_pb2
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2 as forecasting_v1_forecast_model_validation_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2_grpc as forecasting_v1_forecast_model_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_workflow_service_pb2 as pipelines_v1_pipeline_run_workflow_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_workflow_service_pb2_grpc as pipelines_v1_pipeline_run_workflow_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayForecastModelStatusRecord:
    """What relay_forecast_model_status keeps of each NormalizeForecastModel response."""

    status: str
    name: str


class RelayForecastModelStatusSink(Protocol):
    """Where relay_forecast_model_status hands each record."""

    async def deliver(self, record: RelayForecastModelStatusRecord) -> None: ...


class RelayForecastModelStatusPipelineRunWorkflow:
    """Writes records to acme.pipelines.v1.PipelineRunWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_workflow_service_pb2_grpc.PipelineRunWorkflowServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RelayForecastModelStatusRecord) -> None:
        await self.stub.AdvancePipelineRunWorkflow(
            pipelines_v1_pipeline_run_workflow_service_pb2.AdvancePipelineRunWorkflowRequest(
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(pipeline_run_id=record.status),
                pipeline_run_id=record.name,
            ),
            timeout=5,
        )


class RelayForecastModelStatusFeatureFlagValidation:
    """Passes records to acme.featureflags.v1.FeatureFlagValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_validation_service_pb2_grpc.FeatureFlagValidationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RelayForecastModelStatusRecord) -> None:
        await self.stub.ValidateFeatureFlag(
            featureflags_v1_feature_flag_validation_service_pb2.ValidateFeatureFlagRequest(
                feature_flag=featureflags_v1_featureflags_pb2.FeatureFlag(description=record.name),
            ),
            timeout=5,
        )


async def relay_forecast_model_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ForecastModelValidationService/NormalizeForecastModel and hands what it keeps to
    the sink of its kind.
    """
    source = forecasting_v1_forecast_model_validation_service_pb2_grpc.ForecastModelValidationServiceStub(channel)
    response = await source.NormalizeForecastModel(
        forecasting_v1_forecast_model_validation_service_pb2.NormalizeForecastModelRequest(forecast_model_id="current-relay-forecast-model-status"),
        timeout=5,
    )
    entry = RelayForecastModelStatusRecord(
        status=response.result.status,
        name=response.forecast_model.name,
    )
    for sink in (
        RelayForecastModelStatusPipelineRunWorkflow(channel),
        RelayForecastModelStatusFeatureFlagValidation(channel),
    ):
        await sink.deliver(entry)
