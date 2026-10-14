"""Relay forecast models status: reads acme.forecasting.v1.ForecastModelQueryService/BrowseForecastModels and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.forecasting.v1 import forecast_model_query_service_pb2 as forecasting_v1_forecast_model_query_service_pb2
from acme.forecasting.v1 import (
    forecast_model_query_service_pb2_grpc as forecasting_v1_forecast_model_query_service_pb2_grpc,
)
from acme.modelregistry.v1 import deployment_sync_service_pb2 as modelregistry_v1_deployment_sync_service_pb2
from acme.modelregistry.v1 import deployment_sync_service_pb2_grpc as modelregistry_v1_deployment_sync_service_pb2_grpc
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.pipelines.v1 import pipeline_step_export_service_pb2 as pipelines_v1_pipeline_step_export_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_export_service_pb2_grpc as pipelines_v1_pipeline_step_export_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayForecastModelsStatusRecord:
    """What relay_forecast_models_status keeps of each BrowseForecastModels response."""

    status: str
    message: str
    correlation_id: str
    next_page_token: str


class RelayForecastModelsStatusTarget(Protocol):
    """Where relay_forecast_models_status hands each record."""

    async def forward(self, record: RelayForecastModelsStatusRecord) -> None: ...


class RelayForecastModelsStatusAppointmentQuery:
    """Writes records to acme.appointments.v1.AppointmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)

    async def forward(self, record: RelayForecastModelsStatusRecord) -> None:
        await self.stub.FindAppointments(
            appointments_v1_appointment_query_service_pb2.FindAppointmentsRequest(
                order_by=record.correlation_id,
                filter=appointments_v1_appointment_query_service_pb2.FindAppointmentsRequest.Filter(
                    region=record.status,
                ),
            ),
            timeout=30,
        )


class RelayForecastModelsStatusPipelineStepExport:
    """Passes records to acme.pipelines.v1.PipelineStepExportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_export_service_pb2_grpc.PipelineStepExportServiceStub(channel)

    async def forward(self, record: RelayForecastModelsStatusRecord) -> None:
        await self.stub.GetPipelineStepExport(
            pipelines_v1_pipeline_step_export_service_pb2.GetPipelineStepExportRequest(
                pipeline_step_id=record.next_page_token,
            ),
            timeout=30,
        )


class RelayForecastModelsStatusDeploymentSync:
    """Hands records to acme.modelregistry.v1.DeploymentSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_sync_service_pb2_grpc.DeploymentSyncServiceStub(channel)

    @retry_transient
    async def forward(self, record: RelayForecastModelsStatusRecord) -> None:
        await self.stub.PullDeployments(
            modelregistry_v1_deployment_sync_service_pb2.PullDeploymentsRequest(
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(title=record.next_page_token),
                details=modelregistry_v1_deployment_sync_service_pb2.PullDeploymentsRequest.Details(
                    resolution=record.message,
                    checksum=record.status,
                ),
            ),
            timeout=30,
        )


async def relay_forecast_models_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ForecastModelQueryService/BrowseForecastModels and hands what it keeps to the sink
    of its kind.
    """
    source = forecasting_v1_forecast_model_query_service_pb2_grpc.ForecastModelQueryServiceStub(channel)
    found = await source.BrowseForecastModels(
        forecasting_v1_forecast_model_query_service_pb2.BrowseForecastModelsRequest(order_by="main-relay-forecast-models-status"),
        timeout=30,
    )
    record = RelayForecastModelsStatusRecord(
        status=found.result.status,
        message=found.result.message,
        correlation_id=normalize(found.result.correlation_id),
        next_page_token=found.page_info.next_page_token,
    )
    sinks: dict[str, RelayForecastModelsStatusTarget] = {
        "appointment-query": RelayForecastModelsStatusAppointmentQuery(channel),
        "pipeline-step-export": RelayForecastModelsStatusPipelineStepExport(channel),
        "deployment-sync": RelayForecastModelsStatusDeploymentSync(channel),
    }
    sink = sinks.get(os.environ.get("RELAY_FORECAST_MODELS_STATUS_TARGET", ""))
    if sink is None:
        return
    await sink.forward(record)
