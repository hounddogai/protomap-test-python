"""Export forecast model workflow id: reads
acme.forecasting.v1.ForecastModelWorkflowService/AdvanceForecastModelWorkflow and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.featurestore.v1 import feature_view_service_pb2 as featurestore_v1_feature_view_service_pb2
from acme.featurestore.v1 import feature_view_service_pb2_grpc as featurestore_v1_feature_view_service_pb2_grpc
from acme.featurestore.v1 import feature_view_sync_service_pb2 as featurestore_v1_feature_view_sync_service_pb2
from acme.featurestore.v1 import (
    feature_view_sync_service_pb2_grpc as featurestore_v1_feature_view_sync_service_pb2_grpc,
)
from acme.forecasting.v1 import (
    forecast_model_workflow_service_pb2 as forecasting_v1_forecast_model_workflow_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_workflow_service_pb2_grpc as forecasting_v1_forecast_model_workflow_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_sync_service_pb2 as lineage_v1_lineage_node_sync_service_pb2
from acme.lineage.v1 import lineage_node_sync_service_pb2_grpc as lineage_v1_lineage_node_sync_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.merchandising.v1 import collection_query_service_pb2 as merchandising_v1_collection_query_service_pb2
from acme.merchandising.v1 import (
    collection_query_service_pb2_grpc as merchandising_v1_collection_query_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportForecastModelWorkflowIdRecord:
    """What export_forecast_model_workflow_id keeps of each AdvanceForecastModelWorkflow response."""

    correlation_id: str
    status: str
    reference_id: str
    message: str


class ExportForecastModelWorkflowIdWriter(Protocol):
    """Where export_forecast_model_workflow_id hands each record."""

    async def send(self, record: ExportForecastModelWorkflowIdRecord) -> None: ...


class ExportForecastModelWorkflowIdFeatureViewSync:
    """Passes records to acme.featurestore.v1.FeatureViewSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_sync_service_pb2_grpc.FeatureViewSyncServiceStub(channel)

    async def send(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        await self.stub.PushFeatureView(
            featurestore_v1_feature_view_sync_service_pb2.PushFeatureViewRequest(
                details=featurestore_v1_feature_view_sync_service_pb2.PushFeatureViewRequest.Details(
                    checksum=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class ExportForecastModelWorkflowIdFeatureView:
    """Writes records to acme.featurestore.v1.FeatureViewService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_service_pb2_grpc.FeatureViewServiceStub(channel)

    async def send(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        await self.stub.SearchFeatureViews(
            featurestore_v1_feature_view_service_pb2.SearchFeatureViewsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=10,
        )


class ExportForecastModelWorkflowIdCollectionQuery:
    """Sends records to acme.merchandising.v1.CollectionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = merchandising_v1_collection_query_service_pb2_grpc.CollectionQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        await self.stub.BrowseCollections(
            merchandising_v1_collection_query_service_pb2.BrowseCollectionsRequest(
                filter=merchandising_v1_collection_query_service_pb2.BrowseCollectionsRequest.Filter(
                    query=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class ExportForecastModelWorkflowIdLineageNodeSync:
    """Writes records to acme.lineage.v1.LineageNodeSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_sync_service_pb2_grpc.LineageNodeSyncServiceStub(channel)

    async def send(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        await self.stub.SyncLineageNodes(
            lineage_v1_lineage_node_sync_service_pb2.SyncLineageNodesRequest(
                lineage_node=lineage_v1_lineage_pb2.LineageNode(parent_id=record.message),
                details=lineage_v1_lineage_node_sync_service_pb2.SyncLineageNodesRequest.Details(
                    peer_region=record.status,
                ),
            ),
            timeout=10,
        )


class ExportForecastModelWorkflowIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def export_forecast_model_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ForecastModelWorkflowService/AdvanceForecastModelWorkflow and hands what it keeps
    to the sink of its kind.
    """
    upstream = forecasting_v1_forecast_model_workflow_service_pb2_grpc.ForecastModelWorkflowServiceStub(channel)
    response = await upstream.AdvanceForecastModelWorkflow(
        forecasting_v1_forecast_model_workflow_service_pb2.AdvanceForecastModelWorkflowRequest(forecast_model_id="default-export-forecast-model-workflow-id"),
        timeout=10,
    )
    item = ExportForecastModelWorkflowIdRecord(
        correlation_id=response.result.correlation_id,
        status=response.result.status,
        reference_id=response.outcome.reference_id,
        message=response.outcome.message,
    )
    await deliver_export_forecast_model_workflow_id(channel, "feature-view-sync", item)


async def deliver_export_forecast_model_workflow_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportForecastModelWorkflowIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ExportForecastModelWorkflowIdWriter = ExportForecastModelWorkflowIdLogOnly()
    if kind == "feature-view-sync":
        sink = ExportForecastModelWorkflowIdFeatureViewSync(channel)
    elif kind == "feature-view":
        sink = ExportForecastModelWorkflowIdFeatureView(channel)
    elif kind == "collection-query":
        sink = ExportForecastModelWorkflowIdCollectionQuery(channel)
    elif kind == "lineage-node-sync":
        sink = ExportForecastModelWorkflowIdLineageNodeSync(channel)
    await sink.send(record)
