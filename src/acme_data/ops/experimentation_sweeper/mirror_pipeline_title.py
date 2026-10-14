"""Mirror pipeline title: reads acme.pipelines.v1.PipelineApprovalService/RejectPipeline and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc
from acme.metrics.v1 import metric_series_export_service_pb2 as metrics_v1_metric_series_export_service_pb2
from acme.metrics.v1 import metric_series_export_service_pb2_grpc as metrics_v1_metric_series_export_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2 as modelregistry_v1_registered_model_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2_grpc as modelregistry_v1_registered_model_lifecycle_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_approval_service_pb2 as pipelines_v1_pipeline_approval_service_pb2
from acme.pipelines.v1 import pipeline_approval_service_pb2_grpc as pipelines_v1_pipeline_approval_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorPipelineTitleRecord:
    """What mirror_pipeline_title keeps of each RejectPipeline response."""

    title: str
    reference_id: str
    status: str


class MirrorPipelineTitleDestination(Protocol):
    """Where mirror_pipeline_title hands each record."""

    async def apply(self, record: MirrorPipelineTitleRecord) -> None: ...


class MirrorPipelineTitleRegisteredModelLifecycle:
    """Sends records to acme.modelregistry.v1.RegisteredModelLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_lifecycle_service_pb2_grpc.RegisteredModelLifecycleServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: MirrorPipelineTitleRecord) -> None:
        await self.stub.TerminateRegisteredModel(
            modelregistry_v1_registered_model_lifecycle_service_pb2.TerminateRegisteredModelRequest(
                reason=record.title,
                details=modelregistry_v1_registered_model_lifecycle_service_pb2.TerminateRegisteredModelRequest.Details(
                    reason_code=record.status,
                ),
            ),
            timeout=30,
        )


class MirrorPipelineTitleMetricSeriesExport:
    """Hands records to acme.metrics.v1.MetricSeriesExportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_export_service_pb2_grpc.MetricSeriesExportServiceStub(channel)

    async def apply(self, record: MirrorPipelineTitleRecord) -> None:
        await self.stub.ScheduleMetricSeriesExport(
            metrics_v1_metric_series_export_service_pb2.ScheduleMetricSeriesExportRequest(
                details=metrics_v1_metric_series_export_service_pb2.ScheduleMetricSeriesExportRequest.Details(
                    format=record.status,
                    cron=record.reference_id,
                ),
                metric_series_id=record.title,
            ),
            timeout=30,
        )


class MirrorPipelineTitleMetricSeriesAdmin:
    """Sends records to acme.metrics.v1.MetricSeriesAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)

    async def apply(self, record: MirrorPipelineTitleRecord) -> None:
        await self.stub.PurgeMetricSeries(
            metrics_v1_metric_series_admin_service_pb2.PurgeMetricSeriesRequest(
                metric_series_id=record.reference_id,
            ),
            timeout=30,
        )


async def mirror_pipeline_title(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineApprovalService/RejectPipeline and hands what it keeps to the sink of its
    kind.
    """
    origin = pipelines_v1_pipeline_approval_service_pb2_grpc.PipelineApprovalServiceStub(channel)
    response = await origin.RejectPipeline(
        pipelines_v1_pipeline_approval_service_pb2.RejectPipelineRequest(reason="primary-mirror-pipeline-title"),
        timeout=30,
    )
    entry = MirrorPipelineTitleRecord(
        title=response.pipeline.title,
        reference_id=response.outcome.reference_id,
        status=normalize(response.outcome.status),
    )
    sinks: dict[str, MirrorPipelineTitleDestination] = {
        "registered-model-lifecycle": MirrorPipelineTitleRegisteredModelLifecycle(channel),
        "metric-series-export": MirrorPipelineTitleMetricSeriesExport(channel),
        "metric-series-admin": MirrorPipelineTitleMetricSeriesAdmin(channel),
    }
    for kind, sink in sinks.items():
        if kind != "registered-model-lifecycle":
            continue
        await sink.apply(entry)
