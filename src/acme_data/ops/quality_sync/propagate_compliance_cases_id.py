"""Propagate compliance cases id: reads acme.compliance.v1.ComplianceCaseQueryService/FindComplianceCases and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.compliance.v1 import compliance_case_query_service_pb2 as compliance_v1_compliance_case_query_service_pb2
from acme.compliance.v1 import (
    compliance_case_query_service_pb2_grpc as compliance_v1_compliance_case_query_service_pb2_grpc,
)
from acme.customers.v1 import preference_import_service_pb2 as customers_v1_preference_import_service_pb2
from acme.customers.v1 import preference_import_service_pb2_grpc as customers_v1_preference_import_service_pb2_grpc
from acme.documents.v1 import document_validation_service_pb2 as documents_v1_document_validation_service_pb2
from acme.documents.v1 import document_validation_service_pb2_grpc as documents_v1_document_validation_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_lifecycle_service_pb2 as lineage_v1_lineage_edge_lifecycle_service_pb2
from acme.lineage.v1 import (
    lineage_edge_lifecycle_service_pb2_grpc as lineage_v1_lineage_edge_lifecycle_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PropagateComplianceCasesIdRecord:
    """What propagate_compliance_cases_id keeps of each FindComplianceCases response."""

    correlation_id: str
    message: str


class PropagateComplianceCasesIdDestination(Protocol):
    """Where propagate_compliance_cases_id hands each record."""

    async def write(self, record: PropagateComplianceCasesIdRecord) -> None: ...


class PropagateComplianceCasesIdDocumentValidation:
    """Sends records to acme.documents.v1.DocumentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_validation_service_pb2_grpc.DocumentValidationServiceStub(channel)

    @retry_transient
    async def write(self, record: PropagateComplianceCasesIdRecord) -> None:
        await self.stub.CheckDocumentEligibility(
            documents_v1_document_validation_service_pb2.CheckDocumentEligibilityRequest(
                reason=record.message,
            ),
            timeout=30,
        )


class PropagateComplianceCasesIdPreferenceImport:
    """Sends records to acme.customers.v1.PreferenceImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_import_service_pb2_grpc.PreferenceImportServiceStub(channel)

    async def write(self, record: PropagateComplianceCasesIdRecord) -> None:
        await self.stub.CancelPreferenceImport(
            customers_v1_preference_import_service_pb2.CancelPreferenceImportRequest(
                preference_id=record.correlation_id,
                details=customers_v1_preference_import_service_pb2.CancelPreferenceImportRequest.Details(
                    reason_code=record.message,
                ),
            ),
            timeout=30,
        )


class PropagateComplianceCasesIdLineageEdgeLifecycle:
    """Sends records to acme.lineage.v1.LineageEdgeLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_lifecycle_service_pb2_grpc.LineageEdgeLifecycleServiceStub(channel)

    async def write(self, record: PropagateComplianceCasesIdRecord) -> None:
        await self.stub.RenewLineageEdge(
            lineage_v1_lineage_edge_lifecycle_service_pb2.RenewLineageEdgeRequest(
                details=lineage_v1_lineage_edge_lifecycle_service_pb2.RenewLineageEdgeRequest.Details(
                    reason_code=record.message,
                ),
            ),
            timeout=30,
        )


class PropagateComplianceCasesIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: PropagateComplianceCasesIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def propagate_compliance_cases_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.compliance.v1.ComplianceCaseQueryService/FindComplianceCases and hands what it keeps to the sink
    of its kind.
    """
    reader = compliance_v1_compliance_case_query_service_pb2_grpc.ComplianceCaseQueryServiceStub(channel)
    got = await reader.FindComplianceCases(
        compliance_v1_compliance_case_query_service_pb2.FindComplianceCasesRequest(order_by="current-propagate-compliance-cases-id"),
        timeout=30,
    )
    entry = PropagateComplianceCasesIdRecord(
        correlation_id=got.result.correlation_id,
        message=got.result.message,
    )
    await dispatch_propagate_compliance_cases_id(channel, "lineage-edge-lifecycle", entry)


async def dispatch_propagate_compliance_cases_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateComplianceCasesIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PropagateComplianceCasesIdLogOnly().write
    if kind == "document-validation":
        write = PropagateComplianceCasesIdDocumentValidation(channel).write
    elif kind == "preference-import":
        write = PropagateComplianceCasesIdPreferenceImport(channel).write
    elif kind == "lineage-edge-lifecycle":
        write = PropagateComplianceCasesIdLineageEdgeLifecycle(channel).write
    await write(record)
