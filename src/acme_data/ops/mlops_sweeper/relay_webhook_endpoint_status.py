"""Relay webhook endpoint status: reads acme.webhooks.v1.WebhookEndpointService/CloneWebhookEndpoint and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import customer_segment_sync_service_pb2 as customers_v1_customer_segment_sync_service_pb2
from acme.customers.v1 import (
    customer_segment_sync_service_pb2_grpc as customers_v1_customer_segment_sync_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_view_validation_service_pb2 as featurestore_v1_feature_view_validation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_validation_service_pb2_grpc as featurestore_v1_feature_view_validation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.labeling.v1 import labeling_task_service_pb2 as labeling_v1_labeling_task_service_pb2
from acme.labeling.v1 import labeling_task_service_pb2_grpc as labeling_v1_labeling_task_service_pb2_grpc
from acme.webhooks.v1 import webhook_endpoint_service_pb2 as webhooks_v1_webhook_endpoint_service_pb2
from acme.webhooks.v1 import webhook_endpoint_service_pb2_grpc as webhooks_v1_webhook_endpoint_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayWebhookEndpointStatusRecord:
    """What relay_webhook_endpoint_status keeps of each CloneWebhookEndpoint response."""

    status: str
    correlation_id: str


class RelayWebhookEndpointStatusSink(Protocol):
    """Where relay_webhook_endpoint_status hands each record."""

    async def apply(self, record: RelayWebhookEndpointStatusRecord) -> None: ...


class RelayWebhookEndpointStatusLabelingTask:
    """Writes records to acme.labeling.v1.LabelingTaskService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_service_pb2_grpc.LabelingTaskServiceStub(channel)

    async def apply(self, record: RelayWebhookEndpointStatusRecord) -> None:
        await self.stub.UpdateLabelingTask(
            labeling_v1_labeling_task_service_pb2.UpdateLabelingTaskRequest(
                labeling_task=labeling_v1_labeling_pb2.LabelingTask(subject=record.status),
            ),
            timeout=30,
        )


class RelayWebhookEndpointStatusCustomerSegmentSync:
    """Hands records to acme.customers.v1.CustomerSegmentSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_sync_service_pb2_grpc.CustomerSegmentSyncServiceStub(channel)

    async def apply(self, record: RelayWebhookEndpointStatusRecord) -> None:
        await self.stub.GetCustomerSegmentSyncState(
            customers_v1_customer_segment_sync_service_pb2.GetCustomerSegmentSyncStateRequest(
                customer_segment_id=record.status,
            ),
            timeout=30,
        )


class RelayWebhookEndpointStatusFeatureViewValidation:
    """Sends records to acme.featurestore.v1.FeatureViewValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_validation_service_pb2_grpc.FeatureViewValidationServiceStub(channel)

    async def apply(self, record: RelayWebhookEndpointStatusRecord) -> None:
        await self.stub.GetFeatureViewRules(
            featurestore_v1_feature_view_validation_service_pb2.GetFeatureViewRulesRequest(
                feature_view_id=record.correlation_id,
            ),
            timeout=30,
        )


async def relay_webhook_endpoint_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.webhooks.v1.WebhookEndpointService/CloneWebhookEndpoint and hands what it keeps to the sink of its
    kind.
    """
    origin = webhooks_v1_webhook_endpoint_service_pb2_grpc.WebhookEndpointServiceStub(channel)
    got = await origin.CloneWebhookEndpoint(
        webhooks_v1_webhook_endpoint_service_pb2.CloneWebhookEndpointRequest(request_id="primary-relay-webhook-endpoint-status"),
        timeout=30,
    )
    row = RelayWebhookEndpointStatusRecord(
        status=got.result.status,
        correlation_id=normalize(got.result.correlation_id),
    )
    sinks: dict[str, RelayWebhookEndpointStatusSink] = {
        "labeling-task": RelayWebhookEndpointStatusLabelingTask(channel),
        "customer-segment-sync": RelayWebhookEndpointStatusCustomerSegmentSync(channel),
        "feature-view-validation": RelayWebhookEndpointStatusFeatureViewValidation(channel),
    }
    for kind, sink in sinks.items():
        if kind != "feature-view-validation":
            continue
        await sink.apply(row)
