"""Export metric alert export description: reads acme.metrics.v1.MetricAlertExportService/GetMetricAlertExport and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.labeling.v1 import labeling_task_calculation_service_pb2 as labeling_v1_labeling_task_calculation_service_pb2
from acme.labeling.v1 import (
    labeling_task_calculation_service_pb2_grpc as labeling_v1_labeling_task_calculation_service_pb2_grpc,
)
from acme.metrics.v1 import metric_alert_export_service_pb2 as metrics_v1_metric_alert_export_service_pb2
from acme.metrics.v1 import metric_alert_export_service_pb2_grpc as metrics_v1_metric_alert_export_service_pb2_grpc
from acme.travel.v1 import trip_query_service_pb2 as travel_v1_trip_query_service_pb2
from acme.travel.v1 import trip_query_service_pb2_grpc as travel_v1_trip_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportMetricAlertExportDescriptionRecord:
    """What export_metric_alert_export_description keeps of each GetMetricAlertExport response."""

    description: str
    metric_alert_id: str


class ExportMetricAlertExportDescriptionSink(Protocol):
    """Where export_metric_alert_export_description hands each record."""

    async def forward(self, record: ExportMetricAlertExportDescriptionRecord) -> None: ...


class ExportMetricAlertExportDescriptionTripQuery:
    """Writes records to acme.travel.v1.TripQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = travel_v1_trip_query_service_pb2_grpc.TripQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportMetricAlertExportDescriptionRecord) -> None:
        await self.stub.FindTrips(
            travel_v1_trip_query_service_pb2.FindTripsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.description),
            ),
            timeout=30,
        )


class ExportMetricAlertExportDescriptionLabelingTaskCalculation:
    """Passes records to acme.labeling.v1.LabelingTaskCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_calculation_service_pb2_grpc.LabelingTaskCalculationServiceStub(channel)

    async def forward(self, record: ExportMetricAlertExportDescriptionRecord) -> None:
        await self.stub.CompareLabelingTaskOptions(
            labeling_v1_labeling_task_calculation_service_pb2.CompareLabelingTaskOptionsRequest(
                labeling_task_id=record.description,
            ),
            timeout=30,
        )


async def export_metric_alert_export_description(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricAlertExportService/GetMetricAlertExport and hands what it keeps to the sink of
    its kind.
    """
    origin = metrics_v1_metric_alert_export_service_pb2_grpc.MetricAlertExportServiceStub(channel)
    response = await origin.GetMetricAlertExport(
        metrics_v1_metric_alert_export_service_pb2.GetMetricAlertExportRequest(metric_alert_id="current-export-metric-alert-export-description"),
        timeout=30,
    )
    record = ExportMetricAlertExportDescriptionRecord(
        description=response.metric_alert.description,
        metric_alert_id=response.metric_alert.metric_alert_id,
    )
    sinks: dict[str, ExportMetricAlertExportDescriptionSink] = {
        "trip-query": ExportMetricAlertExportDescriptionTripQuery(channel),
        "labeling-task-calculation": ExportMetricAlertExportDescriptionLabelingTaskCalculation(channel),
    }
    sink = sinks.get(os.environ.get("EXPORT_METRIC_ALERT_EXPORT_DESCRIPTION_TARGET", ""))
    if sink is None:
        return
    await sink.forward(record)
