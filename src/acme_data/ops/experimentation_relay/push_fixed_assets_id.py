"""Push fixed assets id: reads acme.assets.v1.FixedAssetQueryService/SummarizeFixedAssets and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.assets.v1 import fixed_asset_query_service_pb2 as assets_v1_fixed_asset_query_service_pb2
from acme.assets.v1 import fixed_asset_query_service_pb2_grpc as assets_v1_fixed_asset_query_service_pb2_grpc
from acme.labeling.v1 import labeling_task_approval_service_pb2 as labeling_v1_labeling_task_approval_service_pb2
from acme.labeling.v1 import (
    labeling_task_approval_service_pb2_grpc as labeling_v1_labeling_task_approval_service_pb2_grpc,
)
from acme.metrics.v1 import metric_alert_query_service_pb2 as metrics_v1_metric_alert_query_service_pb2
from acme.metrics.v1 import metric_alert_query_service_pb2_grpc as metrics_v1_metric_alert_query_service_pb2_grpc
from acme.metrics.v1 import metric_series_export_service_pb2 as metrics_v1_metric_series_export_service_pb2
from acme.metrics.v1 import metric_series_export_service_pb2_grpc as metrics_v1_metric_series_export_service_pb2_grpc
from acme.yards.v1 import yard_calculation_service_pb2 as yards_v1_yard_calculation_service_pb2
from acme.yards.v1 import yard_calculation_service_pb2_grpc as yards_v1_yard_calculation_service_pb2_grpc
from acme.yards.v1 import yards_pb2 as yards_v1_yards_pb2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushFixedAssetsIdRecord:
    """What push_fixed_assets_id keeps of each SummarizeFixedAssets response."""

    correlation_id: str
    timezone: str


class PushFixedAssetsIdSink(Protocol):
    """Where push_fixed_assets_id hands each record."""

    async def write(self, record: PushFixedAssetsIdRecord) -> None: ...


class PushFixedAssetsIdMetricAlertQuery:
    """Writes records to acme.metrics.v1.MetricAlertQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_query_service_pb2_grpc.MetricAlertQueryServiceStub(channel)

    async def write(self, record: PushFixedAssetsIdRecord) -> None:
        await self.stub.SummarizeMetricAlerts(
            metrics_v1_metric_alert_query_service_pb2.SummarizeMetricAlertsRequest(
                details=metrics_v1_metric_alert_query_service_pb2.SummarizeMetricAlertsRequest.Details(
                    format=record.timezone,
                ),
                metric_alert_id=record.correlation_id,
            ),
            timeout=30,
        )


class PushFixedAssetsIdYardCalculation:
    """Hands records to acme.yards.v1.YardCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_calculation_service_pb2_grpc.YardCalculationServiceStub(channel)

    async def write(self, record: PushFixedAssetsIdRecord) -> None:
        await self.stub.QuoteYard(
            yards_v1_yard_calculation_service_pb2.QuoteYardRequest(
                yard=yards_v1_yards_pb2.Yard(code=record.correlation_id),
                reason=record.timezone,
            ),
            timeout=30,
        )


class PushFixedAssetsIdLabelingTaskApproval:
    """Hands records to acme.labeling.v1.LabelingTaskApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_approval_service_pb2_grpc.LabelingTaskApprovalServiceStub(channel)

    async def write(self, record: PushFixedAssetsIdRecord) -> None:
        await self.stub.ApproveLabelingTask(
            labeling_v1_labeling_task_approval_service_pb2.ApproveLabelingTaskRequest(
                labeling_task_id=record.correlation_id,
            ),
            timeout=30,
        )


class PushFixedAssetsIdMetricSeriesExport:
    """Writes records to acme.metrics.v1.MetricSeriesExportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_export_service_pb2_grpc.MetricSeriesExportServiceStub(channel)

    async def write(self, record: PushFixedAssetsIdRecord) -> None:
        await self.stub.ShareMetricSeriesExport(
            metrics_v1_metric_series_export_service_pb2.ShareMetricSeriesExportRequest(
                reason=record.correlation_id,
                details=metrics_v1_metric_series_export_service_pb2.ShareMetricSeriesExportRequest.Details(
                    template_id=record.timezone,
                ),
            ),
            timeout=30,
        )


class PushFixedAssetsIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: PushFixedAssetsIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def push_fixed_assets_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.assets.v1.FixedAssetQueryService/SummarizeFixedAssets and hands what it keeps to the sink of its
    kind.
    """
    upstream = assets_v1_fixed_asset_query_service_pb2_grpc.FixedAssetQueryServiceStub(channel)
    reply = await upstream.SummarizeFixedAssets(
        assets_v1_fixed_asset_query_service_pb2.SummarizeFixedAssetsRequest(fixed_asset_id="current-push-fixed-assets-id"),
        timeout=30,
    )
    entry = PushFixedAssetsIdRecord(
        correlation_id=reply.result.correlation_id,
        timezone=reply.period.timezone,
    )
    await deliver_push_fixed_assets_id(channel, "metric-series-export", entry)


async def deliver_push_fixed_assets_id(channel: grpc.aio.Channel, kind: str, record: PushFixedAssetsIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: PushFixedAssetsIdSink
    match kind:
        case "metric-alert-query":
            sink = PushFixedAssetsIdMetricAlertQuery(channel)
        case "yard-calculation":
            sink = PushFixedAssetsIdYardCalculation(channel)
        case "labeling-task-approval":
            sink = PushFixedAssetsIdLabelingTaskApproval(channel)
        case "metric-series-export":
            sink = PushFixedAssetsIdMetricSeriesExport(channel)
        case _:
            sink = PushFixedAssetsIdLogOnly()
    await sink.write(record)
