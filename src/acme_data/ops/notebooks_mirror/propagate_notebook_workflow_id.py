"""Propagate notebook workflow id: reads acme.datahub.v1.NotebookWorkflowService/ResumeNotebookWorkflow and hands
what it keeps to acme.forecasting.v1.DemandForecastValidationService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.datahub.v1 import notebook_workflow_service_pb2 as datahub_v1_notebook_workflow_service_pb2
from acme.datahub.v1 import notebook_workflow_service_pb2_grpc as datahub_v1_notebook_workflow_service_pb2_grpc
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2 as forecasting_v1_demand_forecast_validation_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2_grpc as forecasting_v1_demand_forecast_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2


@dataclass(frozen=True)
class PropagateNotebookWorkflowIdRecord:
    """What propagate_notebook_workflow_id keeps of each ResumeNotebookWorkflow response."""

    reference_id: str
    correlation_id: str
    notebook_id: str


class PropagateNotebookWorkflowIdDemandForecastValidation:
    """Writes records to acme.forecasting.v1.DemandForecastValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_validation_service_pb2_grpc.DemandForecastValidationServiceStub(
            channel,
        )

    async def write(self, record: PropagateNotebookWorkflowIdRecord) -> None:
        await self.stub.PreviewDemandForecast(
            forecasting_v1_demand_forecast_validation_service_pb2.PreviewDemandForecastRequest(
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(demand_forecast_id=record.correlation_id),
                demand_forecast_id=record.reference_id,
            ),
            timeout=5,
        )


async def propagate_notebook_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.NotebookWorkflowService/ResumeNotebookWorkflow and hands what it keeps to
    acme.forecasting.v1.DemandForecastValidationService.
    """
    reader = datahub_v1_notebook_workflow_service_pb2_grpc.NotebookWorkflowServiceStub(channel)
    got = await reader.ResumeNotebookWorkflow(
        datahub_v1_notebook_workflow_service_pb2.ResumeNotebookWorkflowRequest(reason="nightly-propagate-notebook-workflow-id"),
        timeout=5,
    )
    item = PropagateNotebookWorkflowIdRecord(
        reference_id=got.outcome.reference_id,
        correlation_id=got.result.correlation_id,
        notebook_id=got.notebook.notebook_id,
    )
    await PropagateNotebookWorkflowIdDemandForecastValidation(channel).write(item)
