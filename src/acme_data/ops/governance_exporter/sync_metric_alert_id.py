"""Sync metric alert id: reads acme.metrics.v1.MetricAlertAdminService/LockMetricAlert and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.campaigns.v1 import marketing_campaign_query_service_pb2 as campaigns_v1_marketing_campaign_query_service_pb2
from acme.campaigns.v1 import (
    marketing_campaign_query_service_pb2_grpc as campaigns_v1_marketing_campaign_query_service_pb2_grpc,
)
from acme.metrics.v1 import dashboard_sync_service_pb2 as metrics_v1_dashboard_sync_service_pb2
from acme.metrics.v1 import dashboard_sync_service_pb2_grpc as metrics_v1_dashboard_sync_service_pb2_grpc
from acme.metrics.v1 import metric_alert_admin_service_pb2 as metrics_v1_metric_alert_admin_service_pb2
from acme.metrics.v1 import metric_alert_admin_service_pb2_grpc as metrics_v1_metric_alert_admin_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_sync_service_pb2 as pipelines_v1_pipeline_step_sync_service_pb2
from acme.pipelines.v1 import pipeline_step_sync_service_pb2_grpc as pipelines_v1_pipeline_step_sync_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SyncMetricAlertIdRecord:
    """What sync_metric_alert_id keeps of each LockMetricAlert response."""

    reference_id: str
    message: str
    result_message: str


class SyncMetricAlertIdWriter(Protocol):
    """Where sync_metric_alert_id hands each record."""

    async def deliver(self, record: SyncMetricAlertIdRecord) -> None: ...


class SyncMetricAlertIdPipelineStepSync:
    """Writes records to acme.pipelines.v1.PipelineStepSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_sync_service_pb2_grpc.PipelineStepSyncServiceStub(channel)

    async def deliver(self, record: SyncMetricAlertIdRecord) -> None:
        await self.stub.ReconcilePipelineSteps(
            pipelines_v1_pipeline_step_sync_service_pb2.ReconcilePipelineStepsRequest(
                details=pipelines_v1_pipeline_step_sync_service_pb2.ReconcilePipelineStepsRequest.Details(
                    resolution=record.result_message,
                    checksum=record.reference_id,
                ),
            ),
            timeout=15,
        )


class SyncMetricAlertIdMarketingCampaignQuery:
    """Writes records to acme.campaigns.v1.MarketingCampaignQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = campaigns_v1_marketing_campaign_query_service_pb2_grpc.MarketingCampaignQueryServiceStub(channel)

    async def deliver(self, record: SyncMetricAlertIdRecord) -> None:
        await self.stub.PeekMarketingCampaign(
            campaigns_v1_marketing_campaign_query_service_pb2.PeekMarketingCampaignRequest(
                marketing_campaign_id=record.message,
            ),
            timeout=15,
        )


class SyncMetricAlertIdDashboardSync:
    """Sends records to acme.metrics.v1.DashboardSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_sync_service_pb2_grpc.DashboardSyncServiceStub(channel)

    async def deliver(self, record: SyncMetricAlertIdRecord) -> None:
        await self.stub.GetDashboardSyncState(
            metrics_v1_dashboard_sync_service_pb2.GetDashboardSyncStateRequest(
                dashboard_id=record.result_message,
            ),
            timeout=15,
        )


async def sync_metric_alert_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricAlertAdminService/LockMetricAlert and hands what it keeps to the sink of its kind."""
    source = metrics_v1_metric_alert_admin_service_pb2_grpc.MetricAlertAdminServiceStub(channel)
    response = await source.LockMetricAlert(
        metrics_v1_metric_alert_admin_service_pb2.LockMetricAlertRequest(metric_alert_id="live-sync-metric-alert-id"),
        timeout=15,
    )
    item = SyncMetricAlertIdRecord(
        reference_id=normalize(response.outcome.reference_id),
        message=response.outcome.message,
        result_message=response.result.message,
    )
    sinks: dict[str, SyncMetricAlertIdWriter] = {
        "pipeline-step-sync": SyncMetricAlertIdPipelineStepSync(channel),
        "marketing-campaign-query": SyncMetricAlertIdMarketingCampaignQuery(channel),
        "dashboard-sync": SyncMetricAlertIdDashboardSync(channel),
    }
    for kind, sink in sinks.items():
        if kind != "pipeline-step-sync":
            continue
        await sink.deliver(item)
