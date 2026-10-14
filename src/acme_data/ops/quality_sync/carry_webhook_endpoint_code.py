"""Carry webhook endpoint code: reads acme.webhooks.v1.WebhookEndpointQueryService/PeekWebhookEndpoint and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.configuration.v1 import config_set_service_pb2 as configuration_v1_config_set_service_pb2
from acme.configuration.v1 import config_set_service_pb2_grpc as configuration_v1_config_set_service_pb2_grpc
from acme.labeling.v1 import labeling_task_calculation_service_pb2 as labeling_v1_labeling_task_calculation_service_pb2
from acme.labeling.v1 import (
    labeling_task_calculation_service_pb2_grpc as labeling_v1_labeling_task_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_sync_service_pb2 as pipelines_v1_pipeline_run_sync_service_pb2
from acme.pipelines.v1 import pipeline_run_sync_service_pb2_grpc as pipelines_v1_pipeline_run_sync_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2
from acme.webhooks.v1 import webhook_endpoint_query_service_pb2 as webhooks_v1_webhook_endpoint_query_service_pb2
from acme.webhooks.v1 import (
    webhook_endpoint_query_service_pb2_grpc as webhooks_v1_webhook_endpoint_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CarryWebhookEndpointCodeRecord:
    """What carry_webhook_endpoint_code keeps of each PeekWebhookEndpoint response."""

    code: str
    message: str
    webhook_endpoint_id: str


class CarryWebhookEndpointCodeTarget(Protocol):
    """Where carry_webhook_endpoint_code hands each record."""

    async def write(self, record: CarryWebhookEndpointCodeRecord) -> None: ...


class CarryWebhookEndpointCodeConfigSet:
    """Hands records to acme.configuration.v1.ConfigSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_service_pb2_grpc.ConfigSetServiceStub(channel)

    async def write(self, record: CarryWebhookEndpointCodeRecord) -> None:
        await self.stub.DeleteConfigSet(
            configuration_v1_config_set_service_pb2.DeleteConfigSetRequest(
                reason=record.code,
            ),
            timeout=5,
        )


class CarryWebhookEndpointCodePipelineRunSync:
    """Sends records to acme.pipelines.v1.PipelineRunSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_sync_service_pb2_grpc.PipelineRunSyncServiceStub(channel)

    async def write(self, record: CarryWebhookEndpointCodeRecord) -> None:
        await self.stub.ResolvePipelineRunConflict(
            pipelines_v1_pipeline_run_sync_service_pb2.ResolvePipelineRunConflictRequest(
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(pipeline_run_id=record.webhook_endpoint_id),
                reason=record.code,
                details=pipelines_v1_pipeline_run_sync_service_pb2.ResolvePipelineRunConflictRequest.Details(
                    resolution=record.message,
                ),
            ),
            timeout=5,
        )


class CarryWebhookEndpointCodeLabelingTaskCalculation:
    """Passes records to acme.labeling.v1.LabelingTaskCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_calculation_service_pb2_grpc.LabelingTaskCalculationServiceStub(channel)

    async def write(self, record: CarryWebhookEndpointCodeRecord) -> None:
        await self.stub.CalculateLabelingTask(
            labeling_v1_labeling_task_calculation_service_pb2.CalculateLabelingTaskRequest(
                reason=record.webhook_endpoint_id,
                details=labeling_v1_labeling_task_calculation_service_pb2.CalculateLabelingTaskRequest.Details(
                    currency_code=record.message,
                ),
            ),
            timeout=5,
        )


async def carry_webhook_endpoint_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.webhooks.v1.WebhookEndpointQueryService/PeekWebhookEndpoint and hands what it keeps to the sink of
    its kind.
    """
    upstream = webhooks_v1_webhook_endpoint_query_service_pb2_grpc.WebhookEndpointQueryServiceStub(channel)
    got = await upstream.PeekWebhookEndpoint(
        webhooks_v1_webhook_endpoint_query_service_pb2.PeekWebhookEndpointRequest(webhook_endpoint_id="main-carry-webhook-endpoint-code"),
        timeout=5,
    )
    row = CarryWebhookEndpointCodeRecord(
        code=normalize(got.webhook_endpoint.code),
        message=normalize(got.result.message),
        webhook_endpoint_id=got.webhook_endpoint.webhook_endpoint_id,
    )
    sinks: list[CarryWebhookEndpointCodeTarget] = [
        CarryWebhookEndpointCodeConfigSet(channel),
        CarryWebhookEndpointCodePipelineRunSync(channel),
        CarryWebhookEndpointCodeLabelingTaskCalculation(channel),
    ]
    await sinks[2].write(row)
