"""Replay deployment import message: reads acme.modelregistry.v1.DeploymentImportService/RetryDeploymentImport and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.forecasting.v1 import demand_forecast_service_pb2 as forecasting_v1_demand_forecast_service_pb2
from acme.forecasting.v1 import demand_forecast_service_pb2_grpc as forecasting_v1_demand_forecast_service_pb2_grpc
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2 as forecasting_v1_forecast_model_approval_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2_grpc as forecasting_v1_forecast_model_approval_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.lineage.v1 import lineage_edge_workflow_service_pb2 as lineage_v1_lineage_edge_workflow_service_pb2
from acme.lineage.v1 import lineage_edge_workflow_service_pb2_grpc as lineage_v1_lineage_edge_workflow_service_pb2_grpc
from acme.modelregistry.v1 import deployment_import_service_pb2 as modelregistry_v1_deployment_import_service_pb2
from acme.modelregistry.v1 import (
    deployment_import_service_pb2_grpc as modelregistry_v1_deployment_import_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayDeploymentImportMessageRecord:
    """What replay_deployment_import_message keeps of each RetryDeploymentImport response."""

    message: str
    reference_id: str
    correlation_id: str


class ReplayDeploymentImportMessageWriter(Protocol):
    """Where replay_deployment_import_message hands each record."""

    async def apply(self, record: ReplayDeploymentImportMessageRecord) -> None: ...


class ReplayDeploymentImportMessageDemandForecast:
    """Passes records to acme.forecasting.v1.DemandForecastService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_service_pb2_grpc.DemandForecastServiceStub(channel)

    async def apply(self, record: ReplayDeploymentImportMessageRecord) -> None:
        await self.stub.UpdateDemandForecast(
            forecasting_v1_demand_forecast_service_pb2.UpdateDemandForecastRequest(
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(notes=record.reference_id),
            ),
            timeout=5,
        )


class ReplayDeploymentImportMessageForecastModelApproval:
    """Passes records to acme.forecasting.v1.ForecastModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_approval_service_pb2_grpc.ForecastModelApprovalServiceStub(channel)

    async def apply(self, record: ReplayDeploymentImportMessageRecord) -> None:
        await self.stub.SubmitForecastModel(
            forecasting_v1_forecast_model_approval_service_pb2.SubmitForecastModelRequest(
                reason=record.message,
                forecast_model=forecasting_v1_forecasting_pb2.ForecastModel(
                    name=record.correlation_id,
                    forecast_model_id=record.reference_id,
                ),
            ),
            timeout=5,
        )


class ReplayDeploymentImportMessageLineageEdgeWorkflow:
    """Passes records to acme.lineage.v1.LineageEdgeWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_workflow_service_pb2_grpc.LineageEdgeWorkflowServiceStub(channel)

    @retry_transient
    async def apply(self, record: ReplayDeploymentImportMessageRecord) -> None:
        await self.stub.InspectLineageEdgeWorkflow(
            lineage_v1_lineage_edge_workflow_service_pb2.InspectLineageEdgeWorkflowRequest(
                lineage_edge_id=record.correlation_id,
            ),
            timeout=5,
        )


async def replay_deployment_import_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentImportService/RetryDeploymentImport and hands what it keeps to the sink
    of its kind.
    """
    source = modelregistry_v1_deployment_import_service_pb2_grpc.DeploymentImportServiceStub(channel)
    response = await source.RetryDeploymentImport(
        modelregistry_v1_deployment_import_service_pb2.RetryDeploymentImportRequest(reason="current-replay-deployment-import-message"),
        timeout=5,
    )
    row = ReplayDeploymentImportMessageRecord(
        message=response.outcome.message,
        reference_id=response.outcome.reference_id,
        correlation_id=normalize(response.result.correlation_id),
    )
    for sink in (
        ReplayDeploymentImportMessageDemandForecast(channel),
        ReplayDeploymentImportMessageForecastModelApproval(channel),
        ReplayDeploymentImportMessageLineageEdgeWorkflow(channel),
    ):
        await sink.apply(row)
