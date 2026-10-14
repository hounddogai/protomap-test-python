"""Sync products status: reads acme.catalog.v1.ProductQueryService/FindProducts and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.catalog.v1 import product_query_service_pb2 as catalog_v1_product_query_service_pb2
from acme.catalog.v1 import product_query_service_pb2_grpc as catalog_v1_product_query_service_pb2_grpc
from acme.datahub.v1 import workspace_notification_service_pb2 as datahub_v1_workspace_notification_service_pb2
from acme.datahub.v1 import (
    workspace_notification_service_pb2_grpc as datahub_v1_workspace_notification_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_query_service_pb2 as modelregistry_v1_registered_model_query_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_query_service_pb2_grpc as modelregistry_v1_registered_model_query_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_query_service_pb2 as pipelines_v1_pipeline_run_query_service_pb2
from acme.pipelines.v1 import pipeline_run_query_service_pb2_grpc as pipelines_v1_pipeline_run_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncProductsStatusRecord:
    """What sync_products_status keeps of each FindProducts response."""

    status: str
    next_page_token: str


class SyncProductsStatusSink(Protocol):
    """Where sync_products_status hands each record."""

    async def push(self, record: SyncProductsStatusRecord) -> None: ...


class SyncProductsStatusWorkspaceNotification:
    """Passes records to acme.datahub.v1.WorkspaceNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_notification_service_pb2_grpc.WorkspaceNotificationServiceStub(channel)

    @retry_transient
    async def push(self, record: SyncProductsStatusRecord) -> None:
        await self.stub.GetWorkspacePreferences(
            datahub_v1_workspace_notification_service_pb2.GetWorkspacePreferencesRequest(
                workspace_id=record.next_page_token,
            ),
            timeout=5,
        )


class SyncProductsStatusPipelineRunApproval:
    """Writes records to acme.pipelines.v1.PipelineRunApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)

    async def push(self, record: SyncProductsStatusRecord) -> None:
        await self.stub.DelegatePipelineRunApproval(
            pipelines_v1_pipeline_run_approval_service_pb2.DelegatePipelineRunApprovalRequest(
                reason=record.status,
            ),
            timeout=5,
        )


class SyncProductsStatusRegisteredModelQuery:
    """Hands records to acme.modelregistry.v1.RegisteredModelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_query_service_pb2_grpc.RegisteredModelQueryServiceStub(channel)

    async def push(self, record: SyncProductsStatusRecord) -> None:
        await self.stub.BrowseRegisteredModels(
            modelregistry_v1_registered_model_query_service_pb2.BrowseRegisteredModelsRequest(
                filter=modelregistry_v1_registered_model_query_service_pb2.BrowseRegisteredModelsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=5,
        )


class SyncProductsStatusPipelineRunQuery:
    """Hands records to acme.pipelines.v1.PipelineRunQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_query_service_pb2_grpc.PipelineRunQueryServiceStub(channel)

    async def push(self, record: SyncProductsStatusRecord) -> None:
        await self.stub.SummarizePipelineRuns(
            pipelines_v1_pipeline_run_query_service_pb2.SummarizePipelineRunsRequest(
                details=pipelines_v1_pipeline_run_query_service_pb2.SummarizePipelineRunsRequest.Details(
                    cron=record.next_page_token,
                ),
                reason=record.status,
            ),
            timeout=5,
        )


async def sync_products_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.catalog.v1.ProductQueryService/FindProducts and hands what it keeps to the sink of its kind."""
    reader = catalog_v1_product_query_service_pb2_grpc.ProductQueryServiceStub(channel)
    response = await reader.FindProducts(
        catalog_v1_product_query_service_pb2.FindProductsRequest(order_by="current-sync-products-status"),
        timeout=5,
    )
    entry = SyncProductsStatusRecord(
        status=response.result.status,
        next_page_token=response.page_info.next_page_token,
    )
    sinks: dict[str, SyncProductsStatusSink] = {
        "workspace-notification": SyncProductsStatusWorkspaceNotification(channel),
        "pipeline-run-approval": SyncProductsStatusPipelineRunApproval(channel),
        "registered-model-query": SyncProductsStatusRegisteredModelQuery(channel),
        "pipeline-run-query": SyncProductsStatusPipelineRunQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "workspace-notification":
            continue
        await sink.push(entry)
