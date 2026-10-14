"""Sync annotation id: reads acme.labeling.v1.AnnotationValidationService/ValidateAnnotation and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.authorization.v1 import access_policy_query_service_pb2 as authorization_v1_access_policy_query_service_pb2
from acme.authorization.v1 import (
    access_policy_query_service_pb2_grpc as authorization_v1_access_policy_query_service_pb2_grpc,
)
from acme.customers.v1 import household_workflow_service_pb2 as customers_v1_household_workflow_service_pb2
from acme.customers.v1 import household_workflow_service_pb2_grpc as customers_v1_household_workflow_service_pb2_grpc
from acme.documents.v1 import document_validation_service_pb2 as documents_v1_document_validation_service_pb2
from acme.documents.v1 import document_validation_service_pb2_grpc as documents_v1_document_validation_service_pb2_grpc
from acme.documents.v1 import documents_pb2 as documents_v1_documents_pb2
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2 as keymanagement_v1_crypto_key_calculation_service_pb2,
)
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2_grpc as keymanagement_v1_crypto_key_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_validation_service_pb2 as labeling_v1_annotation_validation_service_pb2
from acme.labeling.v1 import (
    annotation_validation_service_pb2_grpc as labeling_v1_annotation_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncAnnotationIdRecord:
    """What sync_annotation_id keeps of each ValidateAnnotation response."""

    correlation_id: str
    result_correlation_id: str


class SyncAnnotationIdSink(Protocol):
    """Where sync_annotation_id hands each record."""

    async def push(self, record: SyncAnnotationIdRecord) -> None: ...


class SyncAnnotationIdDocumentValidation:
    """Hands records to acme.documents.v1.DocumentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_validation_service_pb2_grpc.DocumentValidationServiceStub(channel)

    async def push(self, record: SyncAnnotationIdRecord) -> None:
        await self.stub.NormalizeDocument(
            documents_v1_document_validation_service_pb2.NormalizeDocumentRequest(
                document=documents_v1_documents_pb2.Document(
                    document_id=record.correlation_id,
                    notes=record.result_correlation_id,
                ),
            ),
            timeout=15,
        )


class SyncAnnotationIdHouseholdWorkflow:
    """Passes records to acme.customers.v1.HouseholdWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_workflow_service_pb2_grpc.HouseholdWorkflowServiceStub(channel)

    @retry_transient
    async def push(self, record: SyncAnnotationIdRecord) -> None:
        await self.stub.RetryHouseholdWorkflow(
            customers_v1_household_workflow_service_pb2.RetryHouseholdWorkflowRequest(
                reason=record.result_correlation_id,
                details=customers_v1_household_workflow_service_pb2.RetryHouseholdWorkflowRequest.Details(
                    initiated_by=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class SyncAnnotationIdCryptoKeyCalculation:
    """Writes records to acme.keymanagement.v1.CryptoKeyCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = keymanagement_v1_crypto_key_calculation_service_pb2_grpc.CryptoKeyCalculationServiceStub(channel)

    async def push(self, record: SyncAnnotationIdRecord) -> None:
        await self.stub.CalculateCryptoKey(
            keymanagement_v1_crypto_key_calculation_service_pb2.CalculateCryptoKeyRequest(
                crypto_key_id=record.result_correlation_id,
            ),
            timeout=15,
        )


class SyncAnnotationIdAccessPolicyQuery:
    """Passes records to acme.authorization.v1.AccessPolicyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = authorization_v1_access_policy_query_service_pb2_grpc.AccessPolicyQueryServiceStub(channel)

    async def push(self, record: SyncAnnotationIdRecord) -> None:
        await self.stub.LookupAccessPolicy(
            authorization_v1_access_policy_query_service_pb2.LookupAccessPolicyRequest(
                access_policy_id=record.correlation_id,
            ),
            timeout=15,
        )


async def sync_annotation_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationValidationService/ValidateAnnotation and hands what it keeps to the sink of
    its kind.
    """
    source = labeling_v1_annotation_validation_service_pb2_grpc.AnnotationValidationServiceStub(channel)
    response = await source.ValidateAnnotation(
        labeling_v1_annotation_validation_service_pb2.ValidateAnnotationRequest(annotation_id="nightly-sync-annotation-id"),
        timeout=15,
    )
    row = SyncAnnotationIdRecord(
        correlation_id=normalize(response.annotation.correlation_id),
        result_correlation_id=response.result.correlation_id,
    )
    sinks: dict[str, SyncAnnotationIdSink] = {
        "document-validation": SyncAnnotationIdDocumentValidation(channel),
        "household-workflow": SyncAnnotationIdHouseholdWorkflow(channel),
        "crypto-key-calculation": SyncAnnotationIdCryptoKeyCalculation(channel),
        "access-policy-query": SyncAnnotationIdAccessPolicyQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "access-policy-query":
            continue
        await sink.push(row)
