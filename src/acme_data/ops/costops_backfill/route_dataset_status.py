"""Route dataset status: reads acme.datasets.v1.DatasetApprovalService/RejectDataset and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import data_share_workflow_service_pb2 as datahub_v1_data_share_workflow_service_pb2
from acme.datahub.v1 import data_share_workflow_service_pb2_grpc as datahub_v1_data_share_workflow_service_pb2_grpc
from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.datasets.v1 import dataset_approval_service_pb2 as datasets_v1_dataset_approval_service_pb2
from acme.datasets.v1 import dataset_approval_service_pb2_grpc as datasets_v1_dataset_approval_service_pb2_grpc
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2 as forecasting_v1_forecast_model_validation_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2_grpc as forecasting_v1_forecast_model_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metric_alert_validation_service_pb2 as metrics_v1_metric_alert_validation_service_pb2
from acme.metrics.v1 import (
    metric_alert_validation_service_pb2_grpc as metrics_v1_metric_alert_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metrics_pb2 as metrics_v1_metrics_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteDatasetStatusRecord:
    """What route_dataset_status keeps of each RejectDataset response."""

    status: str
    message: str
    dataset_id: str
    result_status: str


class RouteDatasetStatusWriter(Protocol):
    """Where route_dataset_status hands each record."""

    async def apply(self, record: RouteDatasetStatusRecord) -> None: ...


class RouteDatasetStatusMetricAlertValidation:
    """Hands records to acme.metrics.v1.MetricAlertValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_validation_service_pb2_grpc.MetricAlertValidationServiceStub(channel)

    @retry_transient
    async def apply(self, record: RouteDatasetStatusRecord) -> None:
        await self.stub.ScoreMetricAlert(
            metrics_v1_metric_alert_validation_service_pb2.ScoreMetricAlertRequest(
                metric_alert_id=record.dataset_id,
                details=metrics_v1_metric_alert_validation_service_pb2.ScoreMetricAlertRequest.Details(
                    currency_code=record.result_status,
                ),
                metric_alert=metrics_v1_metrics_pb2.MetricAlert(name=record.message),
            ),
            timeout=30,
        )


class RouteDatasetStatusDataShareWorkflow:
    """Passes records to acme.datahub.v1.DataShareWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_workflow_service_pb2_grpc.DataShareWorkflowServiceStub(channel)

    async def apply(self, record: RouteDatasetStatusRecord) -> None:
        await self.stub.PauseDataShareWorkflow(
            datahub_v1_data_share_workflow_service_pb2.PauseDataShareWorkflowRequest(
                data_share=datahub_v1_datahub_pb2.DataShare(number=record.status),
                details=datahub_v1_data_share_workflow_service_pb2.PauseDataShareWorkflowRequest.Details(
                    step=record.dataset_id,
                ),
            ),
            timeout=30,
        )


class RouteDatasetStatusForecastModelValidation:
    """Passes records to acme.forecasting.v1.ForecastModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_validation_service_pb2_grpc.ForecastModelValidationServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: RouteDatasetStatusRecord) -> None:
        await self.stub.LintForecastModels(
            forecasting_v1_forecast_model_validation_service_pb2.LintForecastModelsRequest(
                forecast_model_id=record.result_status,
            ),
            timeout=30,
        )


class RouteDatasetStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: RouteDatasetStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def route_dataset_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetApprovalService/RejectDataset and hands what it keeps to the sink of its kind."""
    reader = datasets_v1_dataset_approval_service_pb2_grpc.DatasetApprovalServiceStub(channel)
    reply = await reader.RejectDataset(
        datasets_v1_dataset_approval_service_pb2.RejectDatasetRequest(dataset_id="primary-route-dataset-status"),
        timeout=30,
    )
    item = RouteDatasetStatusRecord(
        status=reply.outcome.status,
        message=normalize(reply.result.message),
        dataset_id=normalize(reply.dataset.dataset_id),
        result_status=reply.result.status,
    )
    await dispatch_route_dataset_status(channel, "data-share-workflow", item)


async def dispatch_route_dataset_status(channel: grpc.aio.Channel, kind: str, record: RouteDatasetStatusRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = RouteDatasetStatusLogOnly().apply
    if kind == "metric-alert-validation":
        write = RouteDatasetStatusMetricAlertValidation(channel).apply
    elif kind == "data-share-workflow":
        write = RouteDatasetStatusDataShareWorkflow(channel).apply
    elif kind == "forecast-model-validation":
        write = RouteDatasetStatusForecastModelValidation(channel).apply
    await write(record)
