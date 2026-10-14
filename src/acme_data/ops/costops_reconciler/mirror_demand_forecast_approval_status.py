"""Mirror demand forecast approval status: reads
acme.forecasting.v1.DemandForecastApprovalService/CommentDemandForecastApproval and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.concessions.v1 import concession_stand_query_service_pb2 as concessions_v1_concession_stand_query_service_pb2
from acme.concessions.v1 import (
    concession_stand_query_service_pb2_grpc as concessions_v1_concession_stand_query_service_pb2_grpc,
)
from acme.forecasting.v1 import (
    demand_forecast_approval_service_pb2 as forecasting_v1_demand_forecast_approval_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_approval_service_pb2_grpc as forecasting_v1_demand_forecast_approval_service_pb2_grpc,
)
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_import_service_pb2 as pipelines_v1_pipeline_run_import_service_pb2
from acme.pipelines.v1 import pipeline_run_import_service_pb2_grpc as pipelines_v1_pipeline_run_import_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorDemandForecastApprovalStatusRecord:
    """What mirror_demand_forecast_approval_status keeps of each CommentDemandForecastApproval response."""

    status: str
    number: str
    outcome_status: str


class MirrorDemandForecastApprovalStatusSink(Protocol):
    """Where mirror_demand_forecast_approval_status hands each record."""

    async def write(self, record: MirrorDemandForecastApprovalStatusRecord) -> None: ...


class MirrorDemandForecastApprovalStatusMetricSeriesAdmin:
    """Writes records to acme.metrics.v1.MetricSeriesAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)

    @retry_transient
    async def write(self, record: MirrorDemandForecastApprovalStatusRecord) -> None:
        await self.stub.PurgeMetricSeries(
            metrics_v1_metric_series_admin_service_pb2.PurgeMetricSeriesRequest(
                reason=record.status,
            ),
            timeout=10,
        )


class MirrorDemandForecastApprovalStatusConcessionStandQuery:
    """Passes records to acme.concessions.v1.ConcessionStandQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = concessions_v1_concession_stand_query_service_pb2_grpc.ConcessionStandQueryServiceStub(channel)

    async def write(self, record: MirrorDemandForecastApprovalStatusRecord) -> None:
        await self.stub.PeekConcessionStand(
            concessions_v1_concession_stand_query_service_pb2.PeekConcessionStandRequest(
                concession_stand_id=record.number,
            ),
            timeout=10,
        )


class MirrorDemandForecastApprovalStatusPipelineRunImport:
    """Writes records to acme.pipelines.v1.PipelineRunImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_import_service_pb2_grpc.PipelineRunImportServiceStub(channel)

    async def write(self, record: MirrorDemandForecastApprovalStatusRecord) -> None:
        await self.stub.GetPipelineRunImportStatus(
            pipelines_v1_pipeline_run_import_service_pb2.GetPipelineRunImportStatusRequest(
                pipeline_run_id=record.number,
            ),
            timeout=10,
        )


async def mirror_demand_forecast_approval_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.DemandForecastApprovalService/CommentDemandForecastApproval and hands what it keeps
    to the sink of its kind.
    """
    origin = forecasting_v1_demand_forecast_approval_service_pb2_grpc.DemandForecastApprovalServiceStub(channel)
    reply = await origin.CommentDemandForecastApproval(
        forecasting_v1_demand_forecast_approval_service_pb2.CommentDemandForecastApprovalRequest(reason="current-mirror-demand-forecast-approval-status"),
        timeout=10,
    )
    item = MirrorDemandForecastApprovalStatusRecord(
        status=reply.result.status,
        number=reply.demand_forecast.number,
        outcome_status=normalize(reply.outcome.status),
    )
    sinks: dict[str, MirrorDemandForecastApprovalStatusSink] = {
        "metric-series-admin": MirrorDemandForecastApprovalStatusMetricSeriesAdmin(channel),
        "concession-stand-query": MirrorDemandForecastApprovalStatusConcessionStandQuery(channel),
        "pipeline-run-import": MirrorDemandForecastApprovalStatusPipelineRunImport(channel),
    }
    await route_mirror_demand_forecast_approval_status(item, "pipeline-run-import", sinks)


async def route_mirror_demand_forecast_approval_status(
    record: MirrorDemandForecastApprovalStatusRecord,
    kind: str,
    sinks: dict[str,
    MirrorDemandForecastApprovalStatusSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.write(record)
