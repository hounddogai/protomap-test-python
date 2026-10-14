"""Push carts id: reads acme.cart.v1.CartQueryService/SummarizeCarts and hands what it keeps to the sink of its kind."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.cart.v1 import cart_query_service_pb2 as cart_v1_cart_query_service_pb2
from acme.cart.v1 import cart_query_service_pb2_grpc as cart_v1_cart_query_service_pb2_grpc
from acme.datasets.v1 import dataset_validation_service_pb2 as datasets_v1_dataset_validation_service_pb2
from acme.datasets.v1 import dataset_validation_service_pb2_grpc as datasets_v1_dataset_validation_service_pb2_grpc
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.pipelines.v1 import pipeline_run_sync_service_pb2 as pipelines_v1_pipeline_run_sync_service_pb2
from acme.pipelines.v1 import pipeline_run_sync_service_pb2_grpc as pipelines_v1_pipeline_run_sync_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_sync_service_pb2 as pipelines_v1_pipeline_step_sync_service_pb2
from acme.pipelines.v1 import pipeline_step_sync_service_pb2_grpc as pipelines_v1_pipeline_step_sync_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushCartsIdRecord:
    """What push_carts_id keeps of each SummarizeCarts response."""

    report_id: str
    message: str
    correlation_id: str
    status: str


class PushCartsIdSink(Protocol):
    """Where push_carts_id hands each record."""

    async def push(self, record: PushCartsIdRecord) -> None: ...


class PushCartsIdDatasetValidation:
    """Hands records to acme.datasets.v1.DatasetValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_validation_service_pb2_grpc.DatasetValidationServiceStub(channel)

    @retry_transient
    async def push(self, record: PushCartsIdRecord) -> None:
        await self.stub.ScoreDataset(
            datasets_v1_dataset_validation_service_pb2.ScoreDatasetRequest(
                reason=record.status,
                details=datasets_v1_dataset_validation_service_pb2.ScoreDatasetRequest.Details(
                    currency_code=record.report_id,
                ),
                dataset=datasets_v1_datasets_pb2.Dataset(code=record.correlation_id),
            ),
            timeout=15,
        )


class PushCartsIdPipelineRunSync:
    """Writes records to acme.pipelines.v1.PipelineRunSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_sync_service_pb2_grpc.PipelineRunSyncServiceStub(channel)

    async def push(self, record: PushCartsIdRecord) -> None:
        await self.stub.SyncPipelineRuns(
            pipelines_v1_pipeline_run_sync_service_pb2.SyncPipelineRunsRequest(
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(pipeline_run_id=record.status),
                reason=record.message,
            ),
            timeout=15,
        )


class PushCartsIdPipelineStepSync:
    """Writes records to acme.pipelines.v1.PipelineStepSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_sync_service_pb2_grpc.PipelineStepSyncServiceStub(channel)

    async def push(self, record: PushCartsIdRecord) -> None:
        await self.stub.PullPipelineSteps(
            pipelines_v1_pipeline_step_sync_service_pb2.PullPipelineStepsRequest(
                details=pipelines_v1_pipeline_step_sync_service_pb2.PullPipelineStepsRequest.Details(
                    peer_region=record.status,
                ),
            ),
            timeout=15,
        )


async def push_carts_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.cart.v1.CartQueryService/SummarizeCarts and hands what it keeps to the sink of its kind."""
    upstream = cart_v1_cart_query_service_pb2_grpc.CartQueryServiceStub(channel)
    found = await upstream.SummarizeCarts(
        cart_v1_cart_query_service_pb2.SummarizeCartsRequest(cart_id="default-push-carts-id"),
        timeout=15,
    )
    entry = PushCartsIdRecord(
        report_id=normalize(found.report_id),
        message=found.result.message,
        correlation_id=normalize(found.result.correlation_id),
        status=normalize(found.result.status),
    )
    sinks: list[PushCartsIdSink] = [
        PushCartsIdDatasetValidation(channel),
        PushCartsIdPipelineRunSync(channel),
        PushCartsIdPipelineStepSync(channel),
    ]
    await sinks[1].push(entry)
