"""Propagate billing accounts message: reads acme.billing.v1.BillingAccountService/ListBillingAccounts and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.billing.v1 import billing_account_service_pb2 as billing_v1_billing_account_service_pb2
from acme.billing.v1 import billing_account_service_pb2_grpc as billing_v1_billing_account_service_pb2_grpc
from acme.metrics.v1 import metric_series_service_pb2 as metrics_v1_metric_series_service_pb2
from acme.metrics.v1 import metric_series_service_pb2_grpc as metrics_v1_metric_series_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_lifecycle_service_pb2 as pipelines_v1_pipeline_step_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc,
)
from acme.webhooks.v1 import webhook_endpoint_query_service_pb2 as webhooks_v1_webhook_endpoint_query_service_pb2
from acme.webhooks.v1 import (
    webhook_endpoint_query_service_pb2_grpc as webhooks_v1_webhook_endpoint_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PropagateBillingAccountsMessageRecord:
    """What propagate_billing_accounts_message keeps of each ListBillingAccounts response."""

    message: str
    status: str


class PropagateBillingAccountsMessageWriter(Protocol):
    """Where propagate_billing_accounts_message hands each record."""

    async def send(self, record: PropagateBillingAccountsMessageRecord) -> None: ...


class PropagateBillingAccountsMessageMetricSeries:
    """Passes records to acme.metrics.v1.MetricSeriesService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_service_pb2_grpc.MetricSeriesServiceStub(channel)

    async def send(self, record: PropagateBillingAccountsMessageRecord) -> None:
        await self.stub.DeleteMetricSeries(
            metrics_v1_metric_series_service_pb2.DeleteMetricSeriesRequest(
                etag=record.message,
            ),
            timeout=15,
        )


class PropagateBillingAccountsMessagePipelineStepLifecycle:
    """Sends records to acme.pipelines.v1.PipelineStepLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc.PipelineStepLifecycleServiceStub(channel)

    async def send(self, record: PropagateBillingAccountsMessageRecord) -> None:
        await self.stub.SchedulePipelineStepExpiry(
            pipelines_v1_pipeline_step_lifecycle_service_pb2.SchedulePipelineStepExpiryRequest(
                details=pipelines_v1_pipeline_step_lifecycle_service_pb2.SchedulePipelineStepExpiryRequest.Details(
                    step=record.status,
                ),
            ),
            timeout=15,
        )


class PropagateBillingAccountsMessageWebhookEndpointQuery:
    """Passes records to acme.webhooks.v1.WebhookEndpointQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = webhooks_v1_webhook_endpoint_query_service_pb2_grpc.WebhookEndpointQueryServiceStub(channel)

    async def send(self, record: PropagateBillingAccountsMessageRecord) -> None:
        await self.stub.SuggestWebhookEndpoints(
            webhooks_v1_webhook_endpoint_query_service_pb2.SuggestWebhookEndpointsRequest(
                filter=webhooks_v1_webhook_endpoint_query_service_pb2.SuggestWebhookEndpointsRequest.Filter(
                    query=record.status,
                ),
            ),
            timeout=15,
        )


async def propagate_billing_accounts_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.billing.v1.BillingAccountService/ListBillingAccounts and hands what it keeps to the sink of its
    kind.
    """
    origin = billing_v1_billing_account_service_pb2_grpc.BillingAccountServiceStub(channel)
    found = await origin.ListBillingAccounts(
        billing_v1_billing_account_service_pb2.ListBillingAccountsRequest(order_by="current-propagate-billing-accounts-message"),
        timeout=15,
    )
    entry = PropagateBillingAccountsMessageRecord(
        message=found.result.message,
        status=normalize(found.result.status),
    )
    await act_on_propagate_billing_accounts_message(channel, "pipeline-step-lifecycle", entry)


async def act_on_propagate_billing_accounts_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateBillingAccountsMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "metric-series": lambda: PropagateBillingAccountsMessageMetricSeries(channel).send(record),
        "pipeline-step-lifecycle": lambda: PropagateBillingAccountsMessagePipelineStepLifecycle(channel).send(record),
        "webhook-endpoint-query": lambda: PropagateBillingAccountsMessageWebhookEndpointQuery(channel).send(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
