"""Export dataset versions status: reads acme.datasets.v1.DatasetVersionQueryService/SummarizeDatasetVersions and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_version_query_service_pb2 as datasets_v1_dataset_version_query_service_pb2
from acme.datasets.v1 import (
    dataset_version_query_service_pb2_grpc as datasets_v1_dataset_version_query_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_value_lifecycle_service_pb2 as featurestore_v1_feature_value_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_lifecycle_service_pb2_grpc as featurestore_v1_feature_value_lifecycle_service_pb2_grpc,
)
from acme.lineage.v1 import impact_import_service_pb2 as lineage_v1_impact_import_service_pb2
from acme.lineage.v1 import impact_import_service_pb2_grpc as lineage_v1_impact_import_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportDatasetVersionsStatusRecord:
    """What export_dataset_versions_status keeps of each SummarizeDatasetVersions response."""

    status: str
    message: str
    correlation_id: str


class ExportDatasetVersionsStatusDestination(Protocol):
    """Where export_dataset_versions_status hands each record."""

    async def send(self, record: ExportDatasetVersionsStatusRecord) -> None: ...


class ExportDatasetVersionsStatusImpactImport:
    """Passes records to acme.lineage.v1.ImpactImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_import_service_pb2_grpc.ImpactImportServiceStub(channel)

    async def send(self, record: ExportDatasetVersionsStatusRecord) -> None:
        await self.stub.GetImpactImportStatus(
            lineage_v1_impact_import_service_pb2.GetImpactImportStatusRequest(
                impact_id=record.correlation_id,
            ),
            timeout=10,
        )


class ExportDatasetVersionsStatusFeatureValueLifecycle:
    """Passes records to acme.featurestore.v1.FeatureValueLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_lifecycle_service_pb2_grpc.FeatureValueLifecycleServiceStub(channel)

    async def send(self, record: ExportDatasetVersionsStatusRecord) -> None:
        await self.stub.TerminateFeatureValue(
            featurestore_v1_feature_value_lifecycle_service_pb2.TerminateFeatureValueRequest(
                details=featurestore_v1_feature_value_lifecycle_service_pb2.TerminateFeatureValueRequest.Details(
                    reason_code=record.status,
                ),
            ),
            timeout=10,
        )


async def export_dataset_versions_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetVersionQueryService/SummarizeDatasetVersions and hands what it keeps to the
    sink of its kind.
    """
    origin = datasets_v1_dataset_version_query_service_pb2_grpc.DatasetVersionQueryServiceStub(channel)
    response = await origin.SummarizeDatasetVersions(
        datasets_v1_dataset_version_query_service_pb2.SummarizeDatasetVersionsRequest(reason="live-export-dataset-versions-status"),
        timeout=10,
    )
    row = ExportDatasetVersionsStatusRecord(
        status=response.result.status,
        message=response.result.message,
        correlation_id=normalize(response.result.correlation_id),
    )
    sinks: dict[str, ExportDatasetVersionsStatusDestination] = {
        "impact-import": ExportDatasetVersionsStatusImpactImport(channel),
        "feature-value-lifecycle": ExportDatasetVersionsStatusFeatureValueLifecycle(channel),
    }
    await route_export_dataset_versions_status(row, "impact-import", sinks)


async def route_export_dataset_versions_status(
    record: ExportDatasetVersionsStatusRecord,
    kind: str,
    sinks: dict[str,
    ExportDatasetVersionsStatusDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.send(record)
