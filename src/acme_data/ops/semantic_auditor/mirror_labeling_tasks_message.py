"""Mirror labeling tasks message: reads acme.labeling.v1.LabelingTaskQueryService/BrowseLabelingTasks and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import feature_value_import_service_pb2 as featurestore_v1_feature_value_import_service_pb2
from acme.featurestore.v1 import (
    feature_value_import_service_pb2_grpc as featurestore_v1_feature_value_import_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2 as labeling_v1_labeling_task_query_service_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2_grpc as labeling_v1_labeling_task_query_service_pb2_grpc
from acme.metrics.v1 import dashboard_history_service_pb2 as metrics_v1_dashboard_history_service_pb2
from acme.metrics.v1 import dashboard_history_service_pb2_grpc as metrics_v1_dashboard_history_service_pb2_grpc
from acme.metrics.v1 import metric_series_validation_service_pb2 as metrics_v1_metric_series_validation_service_pb2
from acme.metrics.v1 import (
    metric_series_validation_service_pb2_grpc as metrics_v1_metric_series_validation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorLabelingTasksMessageRecord:
    """What mirror_labeling_tasks_message keeps of each BrowseLabelingTasks response."""

    message: str
    correlation_id: str


class MirrorLabelingTasksMessageDestination(Protocol):
    """Where mirror_labeling_tasks_message hands each record."""

    async def push(self, record: MirrorLabelingTasksMessageRecord) -> None: ...


class MirrorLabelingTasksMessageMetricSeriesValidation:
    """Writes records to acme.metrics.v1.MetricSeriesValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_validation_service_pb2_grpc.MetricSeriesValidationServiceStub(channel)

    async def push(self, record: MirrorLabelingTasksMessageRecord) -> None:
        await self.stub.GetMetricSeriesRules(
            metrics_v1_metric_series_validation_service_pb2.GetMetricSeriesRulesRequest(
                metric_series_id=record.correlation_id,
            ),
            timeout=5,
        )


class MirrorLabelingTasksMessageFeatureValueImport:
    """Sends records to acme.featurestore.v1.FeatureValueImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_import_service_pb2_grpc.FeatureValueImportServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorLabelingTasksMessageRecord) -> None:
        await self.stub.ValidateFeatureValueImport(
            featurestore_v1_feature_value_import_service_pb2.ValidateFeatureValueImportRequest(
                feature_value=featurestore_v1_featurestore_pb2.FeatureValue(source=record.message),
                details=featurestore_v1_feature_value_import_service_pb2.ValidateFeatureValueImportRequest.Details(
                    locale=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class MirrorLabelingTasksMessageDashboardHistory:
    """Sends records to acme.metrics.v1.DashboardHistoryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_history_service_pb2_grpc.DashboardHistoryServiceStub(channel)

    async def push(self, record: MirrorLabelingTasksMessageRecord) -> None:
        await self.stub.ListDashboardVersions(
            metrics_v1_dashboard_history_service_pb2.ListDashboardVersionsRequest(
                filter=metrics_v1_dashboard_history_service_pb2.ListDashboardVersionsRequest.Filter(
                    query=record.message,
                ),
                order_by=record.correlation_id,
            ),
            timeout=5,
        )


async def mirror_labeling_tasks_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelingTaskQueryService/BrowseLabelingTasks and hands what it keeps to the sink of
    its kind.
    """
    reader = labeling_v1_labeling_task_query_service_pb2_grpc.LabelingTaskQueryServiceStub(channel)
    got = await reader.BrowseLabelingTasks(
        labeling_v1_labeling_task_query_service_pb2.BrowseLabelingTasksRequest(order_by="current-mirror-labeling-tasks-message"),
        timeout=5,
    )
    row = MirrorLabelingTasksMessageRecord(
        message=got.result.message,
        correlation_id=got.result.correlation_id,
    )
    sinks: dict[str, MirrorLabelingTasksMessageDestination] = {
        "metric-series-validation": MirrorLabelingTasksMessageMetricSeriesValidation(channel),
        "feature-value-import": MirrorLabelingTasksMessageFeatureValueImport(channel),
        "dashboard-history": MirrorLabelingTasksMessageDashboardHistory(channel),
    }
    for kind, sink in sinks.items():
        if kind != "metric-series-validation":
            continue
        await sink.push(row)
