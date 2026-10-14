"""Push registered model id: reads acme.modelregistry.v1.RegisteredModelService/DeleteRegisteredModel and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.lineage.v1 import impact_validation_service_pb2 as lineage_v1_impact_validation_service_pb2
from acme.lineage.v1 import impact_validation_service_pb2_grpc as lineage_v1_impact_validation_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.modelregistry.v1 import registered_model_service_pb2 as modelregistry_v1_registered_model_service_pb2
from acme.modelregistry.v1 import (
    registered_model_service_pb2_grpc as modelregistry_v1_registered_model_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_service_pb2 as pipelines_v1_pipeline_service_pb2
from acme.pipelines.v1 import pipeline_service_pb2_grpc as pipelines_v1_pipeline_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushRegisteredModelIdRecord:
    """What push_registered_model_id keeps of each DeleteRegisteredModel response."""

    correlation_id: str
    status: str
    message: str


class PushRegisteredModelIdWriter(Protocol):
    """Where push_registered_model_id hands each record."""

    async def push(self, record: PushRegisteredModelIdRecord) -> None: ...


class PushRegisteredModelIdPipeline:
    """Hands records to acme.pipelines.v1.PipelineService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_service_pb2_grpc.PipelineServiceStub(channel)

    @retry_transient
    async def push(self, record: PushRegisteredModelIdRecord) -> None:
        await self.stub.ListPipelines(
            pipelines_v1_pipeline_service_pb2.ListPipelinesRequest(
                filter=pipelines_v1_pipeline_service_pb2.ListPipelinesRequest.Filter(
                    owner_id=record.correlation_id,
                    region=record.status,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=10,
        )


class PushRegisteredModelIdImpactValidation:
    """Sends records to acme.lineage.v1.ImpactValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_validation_service_pb2_grpc.ImpactValidationServiceStub(channel)

    async def push(self, record: PushRegisteredModelIdRecord) -> None:
        await self.stub.ExplainImpactDecision(
            lineage_v1_impact_validation_service_pb2.ExplainImpactDecisionRequest(
                impact=lineage_v1_lineage_pb2.Impact(subject=record.message),
            ),
            timeout=10,
        )


async def push_registered_model_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelService/DeleteRegisteredModel and hands what it keeps to the sink
    of its kind.
    """
    upstream = modelregistry_v1_registered_model_service_pb2_grpc.RegisteredModelServiceStub(channel)
    got = await upstream.DeleteRegisteredModel(
        modelregistry_v1_registered_model_service_pb2.DeleteRegisteredModelRequest(etag="primary-push-registered-model-id"),
        timeout=10,
    )
    record = PushRegisteredModelIdRecord(
        correlation_id=normalize(got.result.correlation_id),
        status=normalize(got.result.status),
        message=got.result.message,
    )
    sinks: dict[str, PushRegisteredModelIdWriter] = {
        "pipeline": PushRegisteredModelIdPipeline(channel),
        "impact-validation": PushRegisteredModelIdImpactValidation(channel),
    }
    for kind, sink in sinks.items():
        if kind != "impact-validation":
            continue
        await sink.push(record)
