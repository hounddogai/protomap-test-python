"""Copy metric series status: reads acme.metrics.v1.MetricSeriesService/CreateMetricSeries and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.lineage.v1 import lineage_edge_lifecycle_service_pb2 as lineage_v1_lineage_edge_lifecycle_service_pb2
from acme.lineage.v1 import (
    lineage_edge_lifecycle_service_pb2_grpc as lineage_v1_lineage_edge_lifecycle_service_pb2_grpc,
)
from acme.maintenance.v1 import work_order_query_service_pb2 as maintenance_v1_work_order_query_service_pb2
from acme.maintenance.v1 import work_order_query_service_pb2_grpc as maintenance_v1_work_order_query_service_pb2_grpc
from acme.metrics.v1 import metric_series_service_pb2 as metrics_v1_metric_series_service_pb2
from acme.metrics.v1 import metric_series_service_pb2_grpc as metrics_v1_metric_series_service_pb2_grpc
from acme.telehealth.v1 import video_visit_query_service_pb2 as telehealth_v1_video_visit_query_service_pb2
from acme.telehealth.v1 import video_visit_query_service_pb2_grpc as telehealth_v1_video_visit_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyMetricSeriesStatusRecord:
    """What copy_metric_series_status keeps of each CreateMetricSeries response."""

    status: str
    message: str
    metric_series_id: str


class CopyMetricSeriesStatusSink(Protocol):
    """Where copy_metric_series_status hands each record."""

    async def write(self, record: CopyMetricSeriesStatusRecord) -> None: ...


class CopyMetricSeriesStatusWorkOrderQuery:
    """Passes records to acme.maintenance.v1.WorkOrderQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = maintenance_v1_work_order_query_service_pb2_grpc.WorkOrderQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: CopyMetricSeriesStatusRecord) -> None:
        await self.stub.SummarizeWorkOrders(
            maintenance_v1_work_order_query_service_pb2.SummarizeWorkOrdersRequest(
                details=maintenance_v1_work_order_query_service_pb2.SummarizeWorkOrdersRequest.Details(
                    format=record.metric_series_id,
                ),
            ),
            timeout=15,
        )


class CopyMetricSeriesStatusVideoVisitQuery:
    """Sends records to acme.telehealth.v1.VideoVisitQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_query_service_pb2_grpc.VideoVisitQueryServiceStub(channel)

    async def write(self, record: CopyMetricSeriesStatusRecord) -> None:
        await self.stub.SummarizeVideoVisits(
            telehealth_v1_video_visit_query_service_pb2.SummarizeVideoVisitsRequest(
                reason=record.message,
            ),
            timeout=15,
        )


class CopyMetricSeriesStatusLineageEdgeLifecycle:
    """Writes records to acme.lineage.v1.LineageEdgeLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_lifecycle_service_pb2_grpc.LineageEdgeLifecycleServiceStub(channel)

    async def write(self, record: CopyMetricSeriesStatusRecord) -> None:
        await self.stub.RenewLineageEdge(
            lineage_v1_lineage_edge_lifecycle_service_pb2.RenewLineageEdgeRequest(
                reason=record.status,
            ),
            timeout=15,
        )


async def copy_metric_series_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricSeriesService/CreateMetricSeries and hands what it keeps to the sink of its kind."""
    upstream = metrics_v1_metric_series_service_pb2_grpc.MetricSeriesServiceStub(channel)
    got = await upstream.CreateMetricSeries(
        metrics_v1_metric_series_service_pb2.CreateMetricSeriesRequest(request_id="current-copy-metric-series-status"),
        timeout=15,
    )
    record = CopyMetricSeriesStatusRecord(
        status=normalize(got.result.status),
        message=got.result.message,
        metric_series_id=got.metric_series.metric_series_id,
    )
    await act_on_copy_metric_series_status(channel, "lineage-edge-lifecycle", record)


async def act_on_copy_metric_series_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: CopyMetricSeriesStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "work-order-query": lambda: CopyMetricSeriesStatusWorkOrderQuery(channel).write(record),
        "video-visit-query": lambda: CopyMetricSeriesStatusVideoVisitQuery(channel).write(record),
        "lineage-edge-lifecycle": lambda: CopyMetricSeriesStatusLineageEdgeLifecycle(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
