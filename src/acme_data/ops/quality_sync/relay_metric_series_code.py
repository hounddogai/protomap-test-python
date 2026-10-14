"""Relay metric series code: reads acme.metrics.v1.MetricSeriesHistoryService/RevertMetricSeries and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.careplans.v1 import care_plan_calculation_service_pb2 as careplans_v1_care_plan_calculation_service_pb2
from acme.careplans.v1 import (
    care_plan_calculation_service_pb2_grpc as careplans_v1_care_plan_calculation_service_pb2_grpc,
)
from acme.careplans.v1 import careplans_pb2 as careplans_v1_careplans_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.metrics.v1 import metric_series_history_service_pb2 as metrics_v1_metric_series_history_service_pb2
from acme.metrics.v1 import metric_series_history_service_pb2_grpc as metrics_v1_metric_series_history_service_pb2_grpc
from acme.webhooks.v1 import webhook_endpoint_service_pb2 as webhooks_v1_webhook_endpoint_service_pb2
from acme.webhooks.v1 import webhook_endpoint_service_pb2_grpc as webhooks_v1_webhook_endpoint_service_pb2_grpc
from acme.webhooks.v1 import webhooks_pb2 as webhooks_v1_webhooks_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayMetricSeriesCodeRecord:
    """What relay_metric_series_code keeps of each RevertMetricSeries response."""

    code: str
    status: str
    message: str


class RelayMetricSeriesCodeSink(Protocol):
    """Where relay_metric_series_code hands each record."""

    async def deliver(self, record: RelayMetricSeriesCodeRecord) -> None: ...


class RelayMetricSeriesCodeLineageEdgeApproval:
    """Writes records to acme.lineage.v1.LineageEdgeApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RelayMetricSeriesCodeRecord) -> None:
        await self.stub.RejectLineageEdge(
            lineage_v1_lineage_edge_approval_service_pb2.RejectLineageEdgeRequest(
                lineage_edge=lineage_v1_lineage_pb2.LineageEdge(source=record.status, correlation_id=record.code),
                reason=record.message,
            ),
            timeout=15,
        )


class RelayMetricSeriesCodeWebhookEndpoint:
    """Hands records to acme.webhooks.v1.WebhookEndpointService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = webhooks_v1_webhook_endpoint_service_pb2_grpc.WebhookEndpointServiceStub(channel)

    async def deliver(self, record: RelayMetricSeriesCodeRecord) -> None:
        await self.stub.CreateWebhookEndpoint(
            webhooks_v1_webhook_endpoint_service_pb2.CreateWebhookEndpointRequest(
                request_id=record.code,
                webhook_endpoint=webhooks_v1_webhooks_pb2.WebhookEndpoint(
                    webhook_endpoint_id=record.message,
                    name=record.status,
                ),
            ),
            timeout=15,
        )


class RelayMetricSeriesCodeCarePlanCalculation:
    """Passes records to acme.careplans.v1.CarePlanCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_calculation_service_pb2_grpc.CarePlanCalculationServiceStub(channel)

    async def deliver(self, record: RelayMetricSeriesCodeRecord) -> None:
        await self.stub.RecalculateCarePlans(
            careplans_v1_care_plan_calculation_service_pb2.RecalculateCarePlansRequest(
                care_plan=careplans_v1_careplans_pb2.CarePlan(care_plan_id=record.code),
                details=careplans_v1_care_plan_calculation_service_pb2.RecalculateCarePlansRequest.Details(
                    currency_code=record.message,
                ),
            ),
            timeout=15,
        )


async def relay_metric_series_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricSeriesHistoryService/RevertMetricSeries and hands what it keeps to the sink of
    its kind.
    """
    upstream = metrics_v1_metric_series_history_service_pb2_grpc.MetricSeriesHistoryServiceStub(channel)
    found = await upstream.RevertMetricSeries(
        metrics_v1_metric_series_history_service_pb2.RevertMetricSeriesRequest(reason="current-relay-metric-series-code"),
        timeout=15,
    )
    item = RelayMetricSeriesCodeRecord(
        code=normalize(found.metric_series.code),
        status=normalize(found.result.status),
        message=found.outcome.message,
    )
    sinks: list[RelayMetricSeriesCodeSink] = [
        RelayMetricSeriesCodeLineageEdgeApproval(channel),
        RelayMetricSeriesCodeWebhookEndpoint(channel),
        RelayMetricSeriesCodeCarePlanCalculation(channel),
    ]
    await sinks[0].deliver(item)
