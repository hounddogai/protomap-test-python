"""Copy pipeline step status: reads acme.pipelines.v1.PipelineStepLifecycleService/SuspendPipelineStep and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.metrics.v1 import metric_series_validation_service_pb2 as metrics_v1_metric_series_validation_service_pb2
from acme.metrics.v1 import (
    metric_series_validation_service_pb2_grpc as metrics_v1_metric_series_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metrics_pb2 as metrics_v1_metrics_pb2
from acme.pipelines.v1 import pipeline_run_calculation_service_pb2 as pipelines_v1_pipeline_run_calculation_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_calculation_service_pb2_grpc as pipelines_v1_pipeline_run_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_lifecycle_service_pb2 as pipelines_v1_pipeline_step_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc,
)
from acme.shipping.v1 import shipment_query_service_pb2 as shipping_v1_shipment_query_service_pb2
from acme.shipping.v1 import shipment_query_service_pb2_grpc as shipping_v1_shipment_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CopyPipelineStepStatusRecord:
    """What copy_pipeline_step_status keeps of each SuspendPipelineStep response."""

    status: str
    description: str


class CopyPipelineStepStatusTarget(Protocol):
    """Where copy_pipeline_step_status hands each record."""

    async def forward(self, record: CopyPipelineStepStatusRecord) -> None: ...


class CopyPipelineStepStatusShipmentQuery:
    """Sends records to acme.shipping.v1.ShipmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shipping_v1_shipment_query_service_pb2_grpc.ShipmentQueryServiceStub(channel)

    async def forward(self, record: CopyPipelineStepStatusRecord) -> None:
        await self.stub.FindShipments(
            shipping_v1_shipment_query_service_pb2.FindShipmentsRequest(
                order_by=record.description,
                filter=shipping_v1_shipment_query_service_pb2.FindShipmentsRequest.Filter(owner_id=record.status),
            ),
            timeout=30,
        )


class CopyPipelineStepStatusPipelineRunCalculation:
    """Writes records to acme.pipelines.v1.PipelineRunCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_calculation_service_pb2_grpc.PipelineRunCalculationServiceStub(channel)

    async def forward(self, record: CopyPipelineStepStatusRecord) -> None:
        await self.stub.GetPipelineRunRates(
            pipelines_v1_pipeline_run_calculation_service_pb2.GetPipelineRunRatesRequest(
                pipeline_run_id=record.status,
            ),
            timeout=30,
        )


class CopyPipelineStepStatusMetricSeriesValidation:
    """Writes records to acme.metrics.v1.MetricSeriesValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_validation_service_pb2_grpc.MetricSeriesValidationServiceStub(channel)

    async def forward(self, record: CopyPipelineStepStatusRecord) -> None:
        await self.stub.ScoreMetricSeries(
            metrics_v1_metric_series_validation_service_pb2.ScoreMetricSeriesRequest(
                metric_series_id=record.status,
                metric_series=metrics_v1_metrics_pb2.MetricSeries(name=record.description),
            ),
            timeout=30,
        )


async def copy_pipeline_step_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineStepLifecycleService/SuspendPipelineStep and hands what it keeps to the sink
    of its kind.
    """
    source = pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc.PipelineStepLifecycleServiceStub(channel)
    reply = await source.SuspendPipelineStep(
        pipelines_v1_pipeline_step_lifecycle_service_pb2.SuspendPipelineStepRequest(pipeline_step_id="primary-copy-pipeline-step-status"),
        timeout=30,
    )
    row = CopyPipelineStepStatusRecord(
        status=reply.outcome.status,
        description=normalize(reply.pipeline_step.description),
    )
    sinks: dict[str, CopyPipelineStepStatusTarget] = {
        "shipment-query": CopyPipelineStepStatusShipmentQuery(channel),
        "pipeline-run-calculation": CopyPipelineStepStatusPipelineRunCalculation(channel),
        "metric-series-validation": CopyPipelineStepStatusMetricSeriesValidation(channel),
    }
    await route_copy_pipeline_step_status(row, "metric-series-validation", sinks)


async def route_copy_pipeline_step_status(
    record: CopyPipelineStepStatusRecord,
    kind: str,
    sinks: dict[str,
    CopyPipelineStepStatusTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
