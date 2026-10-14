"""Carry metric series watchers id: reads acme.metrics.v1.MetricSeriesNotificationService/NotifyMetricSeriesWatchers
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.assets.v1 import fixed_asset_query_service_pb2 as assets_v1_fixed_asset_query_service_pb2
from acme.assets.v1 import fixed_asset_query_service_pb2_grpc as assets_v1_fixed_asset_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc
from acme.metrics.v1 import metric_series_notification_service_pb2 as metrics_v1_metric_series_notification_service_pb2
from acme.metrics.v1 import (
    metric_series_notification_service_pb2_grpc as metrics_v1_metric_series_notification_service_pb2_grpc,
)
from acme.modelregistry.v1 import deployment_lifecycle_service_pb2 as modelregistry_v1_deployment_lifecycle_service_pb2
from acme.modelregistry.v1 import (
    deployment_lifecycle_service_pb2_grpc as modelregistry_v1_deployment_lifecycle_service_pb2_grpc,
)
from acme.webhooks.v1 import webhook_endpoint_service_pb2 as webhooks_v1_webhook_endpoint_service_pb2
from acme.webhooks.v1 import webhook_endpoint_service_pb2_grpc as webhooks_v1_webhook_endpoint_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryMetricSeriesWatchersIdRecord:
    """What carry_metric_series_watchers_id keeps of each NotifyMetricSeriesWatchers response."""

    metric_series_id: str
    correlation_id: str
    message: str


class CarryMetricSeriesWatchersIdWriter(Protocol):
    """Where carry_metric_series_watchers_id hands each record."""

    async def deliver(self, record: CarryMetricSeriesWatchersIdRecord) -> None: ...


class CarryMetricSeriesWatchersIdWebhookEndpoint:
    """Passes records to acme.webhooks.v1.WebhookEndpointService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = webhooks_v1_webhook_endpoint_service_pb2_grpc.WebhookEndpointServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryMetricSeriesWatchersIdRecord) -> None:
        await self.stub.SearchWebhookEndpoints(
            webhooks_v1_webhook_endpoint_service_pb2.SearchWebhookEndpointsRequest(
                filter=webhooks_v1_webhook_endpoint_service_pb2.SearchWebhookEndpointsRequest.Filter(
                    region=record.message,
                ),
            ),
            timeout=30,
        )


class CarryMetricSeriesWatchersIdFixedAssetQuery:
    """Writes records to acme.assets.v1.FixedAssetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = assets_v1_fixed_asset_query_service_pb2_grpc.FixedAssetQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryMetricSeriesWatchersIdRecord) -> None:
        await self.stub.CountFixedAssets(
            assets_v1_fixed_asset_query_service_pb2.CountFixedAssetsRequest(
                filter=assets_v1_fixed_asset_query_service_pb2.CountFixedAssetsRequest.Filter(
                    region=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.metric_series_id),
                order_by=record.message,
            ),
            timeout=30,
        )


class CarryMetricSeriesWatchersIdMetricSeriesAdmin:
    """Passes records to acme.metrics.v1.MetricSeriesAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryMetricSeriesWatchersIdRecord) -> None:
        await self.stub.InspectMetricSeries(
            metrics_v1_metric_series_admin_service_pb2.InspectMetricSeriesRequest(
                metric_series_id=record.metric_series_id,
            ),
            timeout=30,
        )


class CarryMetricSeriesWatchersIdDeploymentLifecycle:
    """Sends records to acme.modelregistry.v1.DeploymentLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_lifecycle_service_pb2_grpc.DeploymentLifecycleServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryMetricSeriesWatchersIdRecord) -> None:
        await self.stub.GetDeploymentLifecycle(
            modelregistry_v1_deployment_lifecycle_service_pb2.GetDeploymentLifecycleRequest(
                deployment_id=record.metric_series_id,
            ),
            timeout=30,
        )


async def carry_metric_series_watchers_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricSeriesNotificationService/NotifyMetricSeriesWatchers and hands what it keeps to
    the sink of its kind.
    """
    source = metrics_v1_metric_series_notification_service_pb2_grpc.MetricSeriesNotificationServiceStub(channel)
    found = await source.NotifyMetricSeriesWatchers(
        metrics_v1_metric_series_notification_service_pb2.NotifyMetricSeriesWatchersRequest(metric_series_id="main-carry-metric-series-watchers-id"),
        timeout=30,
    )
    row = CarryMetricSeriesWatchersIdRecord(
        metric_series_id=found.metric_series.metric_series_id,
        correlation_id=found.result.correlation_id,
        message=normalize(found.outcome.message),
    )
    sinks: dict[str, CarryMetricSeriesWatchersIdWriter] = {
        "webhook-endpoint": CarryMetricSeriesWatchersIdWebhookEndpoint(channel),
        "fixed-asset-query": CarryMetricSeriesWatchersIdFixedAssetQuery(channel),
        "metric-series-admin": CarryMetricSeriesWatchersIdMetricSeriesAdmin(channel),
        "deployment-lifecycle": CarryMetricSeriesWatchersIdDeploymentLifecycle(channel),
    }
    await route_carry_metric_series_watchers_id(row, "deployment-lifecycle", sinks)


async def route_carry_metric_series_watchers_id(
    record: CarryMetricSeriesWatchersIdRecord,
    kind: str,
    sinks: dict[str,
    CarryMetricSeriesWatchersIdWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].deliver(record)
