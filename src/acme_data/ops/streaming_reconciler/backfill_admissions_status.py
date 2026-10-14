"""Backfill admissions status: reads acme.admissions.v1.AdmissionQueryService/BrowseAdmissions and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.labeling.v1 import annotation_validation_service_pb2 as labeling_v1_annotation_validation_service_pb2
from acme.labeling.v1 import (
    annotation_validation_service_pb2_grpc as labeling_v1_annotation_validation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.pipelines.v1 import pipeline_step_validation_service_pb2 as pipelines_v1_pipeline_step_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_validation_service_pb2_grpc as pipelines_v1_pipeline_step_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillAdmissionsStatusRecord:
    """What backfill_admissions_status keeps of each BrowseAdmissions response."""

    status: str
    message: str
    correlation_id: str


class BackfillAdmissionsStatusTarget(Protocol):
    """Where backfill_admissions_status hands each record."""

    async def write(self, record: BackfillAdmissionsStatusRecord) -> None: ...


class BackfillAdmissionsStatusPipelineStepValidation:
    """Hands records to acme.pipelines.v1.PipelineStepValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_validation_service_pb2_grpc.PipelineStepValidationServiceStub(channel)

    @retry_transient
    async def write(self, record: BackfillAdmissionsStatusRecord) -> None:
        await self.stub.ExplainPipelineStepDecision(
            pipelines_v1_pipeline_step_validation_service_pb2.ExplainPipelineStepDecisionRequest(
                pipeline_step_id=record.status,
            ),
            timeout=10,
        )


class BackfillAdmissionsStatusAnnotationValidation:
    """Sends records to acme.labeling.v1.AnnotationValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_validation_service_pb2_grpc.AnnotationValidationServiceStub(channel)

    @retry_transient
    async def write(self, record: BackfillAdmissionsStatusRecord) -> None:
        await self.stub.ValidateAnnotation(
            labeling_v1_annotation_validation_service_pb2.ValidateAnnotationRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(correlation_id=record.correlation_id),
                reason=record.message,
            ),
            timeout=10,
        )


class BackfillAdmissionsStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: BackfillAdmissionsStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def backfill_admissions_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.admissions.v1.AdmissionQueryService/BrowseAdmissions and hands what it keeps to the sink of its
    kind.
    """
    reader = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)
    reply = await reader.BrowseAdmissions(
        admissions_v1_admission_query_service_pb2.BrowseAdmissionsRequest(order_by="default-backfill-admissions-status"),
        timeout=10,
    )
    entry = BackfillAdmissionsStatusRecord(
        status=normalize(reply.result.status),
        message=reply.result.message,
        correlation_id=reply.result.correlation_id,
    )
    await deliver_backfill_admissions_status(channel, "annotation-validation", entry)


async def deliver_backfill_admissions_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillAdmissionsStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: BackfillAdmissionsStatusTarget
    match kind:
        case "pipeline-step-validation":
            sink = BackfillAdmissionsStatusPipelineStepValidation(channel)
        case "annotation-validation":
            sink = BackfillAdmissionsStatusAnnotationValidation(channel)
        case _:
            sink = BackfillAdmissionsStatusLogOnly()
    await sink.write(record)
