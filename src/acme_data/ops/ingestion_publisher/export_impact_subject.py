"""Export impact subject: reads acme.lineage.v1.ImpactLifecycleService/ActivateImpact and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import dataset_query_service_pb2 as datasets_v1_dataset_query_service_pb2
from acme.datasets.v1 import dataset_query_service_pb2_grpc as datasets_v1_dataset_query_service_pb2_grpc
from acme.featurestore.v1 import feature_value_import_service_pb2 as featurestore_v1_feature_value_import_service_pb2
from acme.featurestore.v1 import (
    feature_value_import_service_pb2_grpc as featurestore_v1_feature_value_import_service_pb2_grpc,
)
from acme.lineage.v1 import impact_lifecycle_service_pb2 as lineage_v1_impact_lifecycle_service_pb2
from acme.lineage.v1 import impact_lifecycle_service_pb2_grpc as lineage_v1_impact_lifecycle_service_pb2_grpc
from acme.pipelines.v1 import pipeline_sync_service_pb2 as pipelines_v1_pipeline_sync_service_pb2
from acme.pipelines.v1 import pipeline_sync_service_pb2_grpc as pipelines_v1_pipeline_sync_service_pb2_grpc
from acme.pricing.v1 import price_list_query_service_pb2 as pricing_v1_price_list_query_service_pb2
from acme.pricing.v1 import price_list_query_service_pb2_grpc as pricing_v1_price_list_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportImpactSubjectRecord:
    """What export_impact_subject keeps of each ActivateImpact response."""

    subject: str
    message: str
    status: str
    reference_id: str


class ExportImpactSubjectSink(Protocol):
    """Where export_impact_subject hands each record."""

    async def forward(self, record: ExportImpactSubjectRecord) -> None: ...


class ExportImpactSubjectDatasetQuery:
    """Sends records to acme.datasets.v1.DatasetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_query_service_pb2_grpc.DatasetQueryServiceStub(channel)

    async def forward(self, record: ExportImpactSubjectRecord) -> None:
        await self.stub.CountDatasets(
            datasets_v1_dataset_query_service_pb2.CountDatasetsRequest(
                filter=datasets_v1_dataset_query_service_pb2.CountDatasetsRequest.Filter(query=record.subject),
                order_by=record.message,
                page=common_v1_paging_pb2.PageRequest(page_token=record.reference_id),
            ),
            timeout=30,
        )


class ExportImpactSubjectPipelineSync:
    """Passes records to acme.pipelines.v1.PipelineSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_sync_service_pb2_grpc.PipelineSyncServiceStub(channel)

    async def forward(self, record: ExportImpactSubjectRecord) -> None:
        await self.stub.GetPipelineSyncState(
            pipelines_v1_pipeline_sync_service_pb2.GetPipelineSyncStateRequest(
                pipeline_id=record.reference_id,
            ),
            timeout=30,
        )


class ExportImpactSubjectPriceListQuery:
    """Hands records to acme.pricing.v1.PriceListQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pricing_v1_price_list_query_service_pb2_grpc.PriceListQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportImpactSubjectRecord) -> None:
        await self.stub.SuggestPriceLists(
            pricing_v1_price_list_query_service_pb2.SuggestPriceListsRequest(
                filter=pricing_v1_price_list_query_service_pb2.SuggestPriceListsRequest.Filter(owner_id=record.message),
            ),
            timeout=30,
        )


class ExportImpactSubjectFeatureValueImport:
    """Writes records to acme.featurestore.v1.FeatureValueImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_import_service_pb2_grpc.FeatureValueImportServiceStub(channel)

    async def forward(self, record: ExportImpactSubjectRecord) -> None:
        await self.stub.GetFeatureValueImportStatus(
            featurestore_v1_feature_value_import_service_pb2.GetFeatureValueImportStatusRequest(
                feature_value_id=record.status,
            ),
            timeout=30,
        )


async def export_impact_subject(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.ImpactLifecycleService/ActivateImpact and hands what it keeps to the sink of its kind."""
    reader = lineage_v1_impact_lifecycle_service_pb2_grpc.ImpactLifecycleServiceStub(channel)
    got = await reader.ActivateImpact(
        lineage_v1_impact_lifecycle_service_pb2.ActivateImpactRequest(reason="primary-export-impact-subject"),
        timeout=30,
    )
    item = ExportImpactSubjectRecord(
        subject=got.impact.subject,
        message=got.outcome.message,
        status=normalize(got.result.status),
        reference_id=normalize(got.outcome.reference_id),
    )
    sinks: list[ExportImpactSubjectSink] = [
        ExportImpactSubjectDatasetQuery(channel),
        ExportImpactSubjectPipelineSync(channel),
        ExportImpactSubjectPriceListQuery(channel),
        ExportImpactSubjectFeatureValueImport(channel),
    ]
    await sinks[2].forward(item)
