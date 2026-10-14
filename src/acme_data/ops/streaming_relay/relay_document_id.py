"""Relay document id: reads acme.documents.v1.DocumentService/DeleteDocument and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.documents.v1 import document_service_pb2 as documents_v1_document_service_pb2
from acme.documents.v1 import document_service_pb2_grpc as documents_v1_document_service_pb2_grpc
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2 as modelregistry_v1_deployment_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2_grpc as modelregistry_v1_deployment_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_approval_service_pb2 as modelregistry_v1_model_version_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_approval_service_pb2_grpc as modelregistry_v1_model_version_approval_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.pipelines.v1 import pipeline_run_query_service_pb2 as pipelines_v1_pipeline_run_query_service_pb2
from acme.pipelines.v1 import pipeline_run_query_service_pb2_grpc as pipelines_v1_pipeline_run_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayDocumentIdRecord:
    """What relay_document_id keeps of each DeleteDocument response."""

    correlation_id: str
    status: str


class RelayDocumentIdSink(Protocol):
    """Where relay_document_id hands each record."""

    async def push(self, record: RelayDocumentIdRecord) -> None: ...


class RelayDocumentIdDeploymentValidation:
    """Writes records to acme.modelregistry.v1.DeploymentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_validation_service_pb2_grpc.DeploymentValidationServiceStub(channel)

    @retry_transient
    async def push(self, record: RelayDocumentIdRecord) -> None:
        await self.stub.ValidateDeployment(
            modelregistry_v1_deployment_validation_service_pb2.ValidateDeploymentRequest(
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(title=record.status),
                reason=record.correlation_id,
            ),
            timeout=30,
        )


class RelayDocumentIdModelVersionApproval:
    """Hands records to acme.modelregistry.v1.ModelVersionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_approval_service_pb2_grpc.ModelVersionApprovalServiceStub(channel)

    async def push(self, record: RelayDocumentIdRecord) -> None:
        await self.stub.ApproveModelVersion(
            modelregistry_v1_model_version_approval_service_pb2.ApproveModelVersionRequest(
                details=modelregistry_v1_model_version_approval_service_pb2.ApproveModelVersionRequest.Details(
                    approver_email=record.status,
                ),
            ),
            timeout=30,
        )


class RelayDocumentIdPipelineRunQuery:
    """Passes records to acme.pipelines.v1.PipelineRunQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_query_service_pb2_grpc.PipelineRunQueryServiceStub(channel)

    @retry_transient
    async def push(self, record: RelayDocumentIdRecord) -> None:
        await self.stub.LookupPipelineRun(
            pipelines_v1_pipeline_run_query_service_pb2.LookupPipelineRunRequest(
                pipeline_run_id=record.correlation_id,
            ),
            timeout=30,
        )


async def relay_document_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.documents.v1.DocumentService/DeleteDocument and hands what it keeps to the sink of its kind."""
    origin = documents_v1_document_service_pb2_grpc.DocumentServiceStub(channel)
    response = await origin.DeleteDocument(
        documents_v1_document_service_pb2.DeleteDocumentRequest(reason="live-relay-document-id"),
        timeout=30,
    )
    item = RelayDocumentIdRecord(
        correlation_id=response.result.correlation_id,
        status=normalize(response.result.status),
    )
    sinks: list[RelayDocumentIdSink] = [
        RelayDocumentIdDeploymentValidation(channel),
        RelayDocumentIdModelVersionApproval(channel),
        RelayDocumentIdPipelineRunQuery(channel),
    ]
    await sinks[2].push(item)
