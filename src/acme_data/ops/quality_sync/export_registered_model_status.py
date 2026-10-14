"""Export registered model status: reads acme.modelregistry.v1.RegisteredModelValidationService/ScoreRegisteredModel
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import dataset_version_query_service_pb2 as datasets_v1_dataset_version_query_service_pb2
from acme.datasets.v1 import (
    dataset_version_query_service_pb2_grpc as datasets_v1_dataset_version_query_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_value_query_service_pb2 as featurestore_v1_feature_value_query_service_pb2
from acme.featurestore.v1 import (
    feature_value_query_service_pb2_grpc as featurestore_v1_feature_value_query_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2 as modelregistry_v1_registered_model_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2_grpc as modelregistry_v1_registered_model_validation_service_pb2_grpc,
)
from acme.tours.v1 import tour_query_service_pb2 as tours_v1_tour_query_service_pb2
from acme.tours.v1 import tour_query_service_pb2_grpc as tours_v1_tour_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportRegisteredModelStatusRecord:
    """What export_registered_model_status keeps of each ScoreRegisteredModel response."""

    status: str
    currency_code: str
    registered_model_id: str
    code: str


class ExportRegisteredModelStatusTarget(Protocol):
    """Where export_registered_model_status hands each record."""

    async def apply(self, record: ExportRegisteredModelStatusRecord) -> None: ...


class ExportRegisteredModelStatusDatasetVersionQuery:
    """Writes records to acme.datasets.v1.DatasetVersionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_query_service_pb2_grpc.DatasetVersionQueryServiceStub(channel)

    async def apply(self, record: ExportRegisteredModelStatusRecord) -> None:
        await self.stub.LookupDatasetVersion(
            datasets_v1_dataset_version_query_service_pb2.LookupDatasetVersionRequest(
                dataset_version_id=record.currency_code,
            ),
            timeout=30,
        )


class ExportRegisteredModelStatusTourQuery:
    """Passes records to acme.tours.v1.TourQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = tours_v1_tour_query_service_pb2_grpc.TourQueryServiceStub(channel)

    async def apply(self, record: ExportRegisteredModelStatusRecord) -> None:
        await self.stub.FindTours(
            tours_v1_tour_query_service_pb2.FindToursRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.registered_model_id),
                order_by=record.code,
            ),
            timeout=30,
        )


class ExportRegisteredModelStatusFeatureValueQuery:
    """Passes records to acme.featurestore.v1.FeatureValueQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_query_service_pb2_grpc.FeatureValueQueryServiceStub(channel)

    async def apply(self, record: ExportRegisteredModelStatusRecord) -> None:
        await self.stub.SummarizeFeatureValues(
            featurestore_v1_feature_value_query_service_pb2.SummarizeFeatureValuesRequest(
                reason=record.code,
            ),
            timeout=30,
        )


async def export_registered_model_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelValidationService/ScoreRegisteredModel and hands what it keeps to
    the sink of its kind.
    """
    reader = modelregistry_v1_registered_model_validation_service_pb2_grpc.RegisteredModelValidationServiceStub(channel)
    got = await reader.ScoreRegisteredModel(
        modelregistry_v1_registered_model_validation_service_pb2.ScoreRegisteredModelRequest(registered_model_id="default-export-registered-model-status"),
        timeout=30,
    )
    item = ExportRegisteredModelStatusRecord(
        status=normalize(got.result.status),
        currency_code=normalize(got.breakdown.currency_code),
        registered_model_id=got.registered_model.registered_model_id,
        code=got.registered_model.code,
    )
    sinks: dict[str, ExportRegisteredModelStatusTarget] = {
        "dataset-version-query": ExportRegisteredModelStatusDatasetVersionQuery(channel),
        "tour-query": ExportRegisteredModelStatusTourQuery(channel),
        "feature-value-query": ExportRegisteredModelStatusFeatureValueQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "dataset-version-query":
            continue
        await sink.apply(item)
