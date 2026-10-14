"""Route document number: reads acme.documents.v1.DocumentService/GetDocument and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_validation_service_pb2 as analytics_v1_cohort_validation_service_pb2
from acme.analytics.v1 import cohort_validation_service_pb2_grpc as analytics_v1_cohort_validation_service_pb2_grpc
from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.documents.v1 import document_service_pb2 as documents_v1_document_service_pb2
from acme.documents.v1 import document_service_pb2_grpc as documents_v1_document_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_sync_service_pb2 as pipelines_v1_pipeline_run_sync_service_pb2
from acme.pipelines.v1 import pipeline_run_sync_service_pb2_grpc as pipelines_v1_pipeline_run_sync_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteDocumentNumberRecord:
    """What route_document_number keeps of each GetDocument response."""

    number: str
    notes: str


class RouteDocumentNumberSink(Protocol):
    """Where route_document_number hands each record."""

    async def send(self, record: RouteDocumentNumberRecord) -> None: ...


class RouteDocumentNumberDataSchemaApproval:
    """Passes records to acme.datasets.v1.DataSchemaApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)

    async def send(self, record: RouteDocumentNumberRecord) -> None:
        await self.stub.EscalateDataSchema(
            datasets_v1_data_schema_approval_service_pb2.EscalateDataSchemaRequest(
                data_schema=datasets_v1_datasets_pb2.DataSchema(name=record.notes, data_schema_id=record.number),
            ),
            timeout=5,
        )


class RouteDocumentNumberCohortValidation:
    """Writes records to acme.analytics.v1.CohortValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_validation_service_pb2_grpc.CohortValidationServiceStub(channel)

    async def send(self, record: RouteDocumentNumberRecord) -> None:
        await self.stub.ScoreCohort(
            analytics_v1_cohort_validation_service_pb2.ScoreCohortRequest(
                cohort_id=record.number,
            ),
            timeout=5,
        )


class RouteDocumentNumberPipelineRunSync:
    """Hands records to acme.pipelines.v1.PipelineRunSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_sync_service_pb2_grpc.PipelineRunSyncServiceStub(channel)

    async def send(self, record: RouteDocumentNumberRecord) -> None:
        await self.stub.ResolvePipelineRunConflict(
            pipelines_v1_pipeline_run_sync_service_pb2.ResolvePipelineRunConflictRequest(
                details=pipelines_v1_pipeline_run_sync_service_pb2.ResolvePipelineRunConflictRequest.Details(
                    peer_region=record.notes,
                ),
            ),
            timeout=5,
        )


class RouteDocumentNumberLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: RouteDocumentNumberRecord) -> None:
        log.info("no sink for record %s", record.number)


async def route_document_number(channel: grpc.aio.Channel) -> None:
    """Reads acme.documents.v1.DocumentService/GetDocument and hands what it keeps to the sink of its kind."""
    upstream = documents_v1_document_service_pb2_grpc.DocumentServiceStub(channel)
    found = await upstream.GetDocument(
        documents_v1_document_service_pb2.GetDocumentRequest(document_id="primary-route-document-number"),
        timeout=5,
    )
    row = RouteDocumentNumberRecord(
        number=found.document.number,
        notes=normalize(found.document.notes),
    )
    await deliver_route_document_number(channel, "data-schema-approval", row)


async def deliver_route_document_number(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteDocumentNumberRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: RouteDocumentNumberSink
    match kind:
        case "data-schema-approval":
            sink = RouteDocumentNumberDataSchemaApproval(channel)
        case "cohort-validation":
            sink = RouteDocumentNumberCohortValidation(channel)
        case "pipeline-run-sync":
            sink = RouteDocumentNumberPipelineRunSync(channel)
        case _:
            sink = RouteDocumentNumberLogOnly()
    await sink.send(record)
