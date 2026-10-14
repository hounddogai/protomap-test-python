"""Route pipelines message: reads acme.pipelines.v1.PipelineQueryService/CountPipelines and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_workflow_service_pb2 as analytics_v1_analytics_event_workflow_service_pb2
from acme.analytics.v1 import (
    analytics_event_workflow_service_pb2_grpc as analytics_v1_analytics_event_workflow_service_pb2_grpc,
)
from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_calculation_service_pb2 as analytics_v1_cohort_calculation_service_pb2
from acme.analytics.v1 import cohort_calculation_service_pb2_grpc as analytics_v1_cohort_calculation_service_pb2_grpc
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc
from acme.pipelines.v1 import pipeline_query_service_pb2 as pipelines_v1_pipeline_query_service_pb2
from acme.pipelines.v1 import pipeline_query_service_pb2_grpc as pipelines_v1_pipeline_query_service_pb2_grpc


@dataclass(frozen=True)
class RoutePipelinesMessageRecord:
    """What route_pipelines_message keeps of each CountPipelines response."""

    message: str
    correlation_id: str
    status: str


class RoutePipelinesMessageDestination(Protocol):
    """Where route_pipelines_message hands each record."""

    async def deliver(self, record: RoutePipelinesMessageRecord) -> None: ...


class RoutePipelinesMessageMetricSeriesAdmin:
    """Passes records to acme.metrics.v1.MetricSeriesAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)

    async def deliver(self, record: RoutePipelinesMessageRecord) -> None:
        await self.stub.InspectMetricSeries(
            metrics_v1_metric_series_admin_service_pb2.InspectMetricSeriesRequest(
                metric_series_id=record.correlation_id,
            ),
            timeout=10,
        )


class RoutePipelinesMessageCohortCalculation:
    """Passes records to acme.analytics.v1.CohortCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_calculation_service_pb2_grpc.CohortCalculationServiceStub(channel)

    async def deliver(self, record: RoutePipelinesMessageRecord) -> None:
        await self.stub.RecalculateCohorts(
            analytics_v1_cohort_calculation_service_pb2.RecalculateCohortsRequest(
                cohort=analytics_v1_analytics_pb2.Cohort(cohort_id=record.message, name=record.status),
                reason=record.correlation_id,
            ),
            timeout=10,
        )


class RoutePipelinesMessageAnalyticsEventWorkflow:
    """Sends records to acme.analytics.v1.AnalyticsEventWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_event_workflow_service_pb2_grpc.AnalyticsEventWorkflowServiceStub(channel)

    async def deliver(self, record: RoutePipelinesMessageRecord) -> None:
        await self.stub.CancelAnalyticsEventWorkflow(
            analytics_v1_analytics_event_workflow_service_pb2.CancelAnalyticsEventWorkflowRequest(
                analytics_event=analytics_v1_analytics_pb2.AnalyticsEvent(analytics_event_id=record.status),
                details=analytics_v1_analytics_event_workflow_service_pb2.CancelAnalyticsEventWorkflowRequest.Details(
                    step=record.correlation_id,
                ),
            ),
            timeout=10,
        )


async def route_pipelines_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineQueryService/CountPipelines and hands what it keeps to the sink of its kind."""
    upstream = pipelines_v1_pipeline_query_service_pb2_grpc.PipelineQueryServiceStub(channel)
    got = await upstream.CountPipelines(
        pipelines_v1_pipeline_query_service_pb2.CountPipelinesRequest(order_by="live-route-pipelines-message"),
        timeout=10,
    )
    row = RoutePipelinesMessageRecord(
        message=got.result.message,
        correlation_id=got.result.correlation_id,
        status=got.result.status,
    )
    sinks: dict[str, RoutePipelinesMessageDestination] = {
        "metric-series-admin": RoutePipelinesMessageMetricSeriesAdmin(channel),
        "cohort-calculation": RoutePipelinesMessageCohortCalculation(channel),
        "analytics-event-workflow": RoutePipelinesMessageAnalyticsEventWorkflow(channel),
    }
    await route_route_pipelines_message(row, "metric-series-admin", sinks)


async def route_route_pipelines_message(
    record: RoutePipelinesMessageRecord,
    kind: str,
    sinks: dict[str,
    RoutePipelinesMessageDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.deliver(record)
