"""Sync notebook number: reads acme.datahub.v1.NotebookService/GetNotebook and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import notebook_service_pb2 as datahub_v1_notebook_service_pb2
from acme.datahub.v1 import notebook_service_pb2_grpc as datahub_v1_notebook_service_pb2_grpc
from acme.datasets.v1 import dataset_service_pb2 as datasets_v1_dataset_service_pb2
from acme.datasets.v1 import dataset_service_pb2_grpc as datasets_v1_dataset_service_pb2_grpc
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.featurestore.v1 import feature_value_import_service_pb2 as featurestore_v1_feature_value_import_service_pb2
from acme.featurestore.v1 import (
    feature_value_import_service_pb2_grpc as featurestore_v1_feature_value_import_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2 as recommendations_v1_recommendation_model_validation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2_grpc as recommendations_v1_recommendation_model_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SyncNotebookNumberRecord:
    """What sync_notebook_number keeps of each GetNotebook response."""

    number: str
    status: str


class SyncNotebookNumberTarget(Protocol):
    """Where sync_notebook_number hands each record."""

    async def push(self, record: SyncNotebookNumberRecord) -> None: ...


class SyncNotebookNumberRecommendationModelValidation:
    """Hands records to acme.recommendations.v1.RecommendationModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_validation_service_pb2_grpc.RecommendationModelValidationServiceStub(
            channel,
        )

    async def push(self, record: SyncNotebookNumberRecord) -> None:
        await self.stub.ValidateRecommendationModel(
            recommendations_v1_recommendation_model_validation_service_pb2.ValidateRecommendationModelRequest(
                reason=record.status,
            ),
            timeout=5,
        )


class SyncNotebookNumberDataset:
    """Hands records to acme.datasets.v1.DatasetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_service_pb2_grpc.DatasetServiceStub(channel)

    async def push(self, record: SyncNotebookNumberRecord) -> None:
        await self.stub.UpdateDataset(
            datasets_v1_dataset_service_pb2.UpdateDatasetRequest(
                dataset=datasets_v1_datasets_pb2.Dataset(code=record.status),
            ),
            timeout=5,
        )


class SyncNotebookNumberFeatureValueImport:
    """Writes records to acme.featurestore.v1.FeatureValueImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_import_service_pb2_grpc.FeatureValueImportServiceStub(channel)

    async def push(self, record: SyncNotebookNumberRecord) -> None:
        await self.stub.ValidateFeatureValueImport(
            featurestore_v1_feature_value_import_service_pb2.ValidateFeatureValueImportRequest(
                details=featurestore_v1_feature_value_import_service_pb2.ValidateFeatureValueImportRequest.Details(
                    locale=record.status,
                ),
                feature_value=featurestore_v1_featurestore_pb2.FeatureValue(source=record.number),
            ),
            timeout=5,
        )


async def sync_notebook_number(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.NotebookService/GetNotebook and hands what it keeps to the sink of its kind."""
    reader = datahub_v1_notebook_service_pb2_grpc.NotebookServiceStub(channel)
    found = await reader.GetNotebook(
        datahub_v1_notebook_service_pb2.GetNotebookRequest(notebook_id="current-sync-notebook-number"),
        timeout=5,
    )
    record = SyncNotebookNumberRecord(
        number=normalize(found.notebook.number),
        status=found.result.status,
    )
    sinks: list[SyncNotebookNumberTarget] = [
        SyncNotebookNumberRecommendationModelValidation(channel),
        SyncNotebookNumberDataset(channel),
        SyncNotebookNumberFeatureValueImport(channel),
    ]
    await sinks[2].push(record)
