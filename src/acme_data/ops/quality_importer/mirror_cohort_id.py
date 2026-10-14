"""Mirror cohort id: reads acme.analytics.v1.CohortApprovalService/RecallCohort and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_approval_service_pb2 as analytics_v1_cohort_approval_service_pb2
from acme.analytics.v1 import cohort_approval_service_pb2_grpc as analytics_v1_cohort_approval_service_pb2_grpc
from acme.datahub.v1 import data_share_validation_service_pb2 as datahub_v1_data_share_validation_service_pb2
from acme.datahub.v1 import data_share_validation_service_pb2_grpc as datahub_v1_data_share_validation_service_pb2_grpc
from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.pipelines.v1 import pipeline_run_import_service_pb2 as pipelines_v1_pipeline_run_import_service_pb2
from acme.pipelines.v1 import pipeline_run_import_service_pb2_grpc as pipelines_v1_pipeline_run_import_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorCohortIdRecord:
    """What mirror_cohort_id keeps of each RecallCohort response."""

    correlation_id: str
    status: str
    cohort_id: str
    reference_id: str


class MirrorCohortIdSink(Protocol):
    """Where mirror_cohort_id hands each record."""

    async def forward(self, record: MirrorCohortIdRecord) -> None: ...


class MirrorCohortIdDataShareValidation:
    """Sends records to acme.datahub.v1.DataShareValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_validation_service_pb2_grpc.DataShareValidationServiceStub(channel)

    async def forward(self, record: MirrorCohortIdRecord) -> None:
        await self.stub.ExplainDataShareDecision(
            datahub_v1_data_share_validation_service_pb2.ExplainDataShareDecisionRequest(
                data_share=datahub_v1_datahub_pb2.DataShare(notes=record.cohort_id),
                reason=record.correlation_id,
                data_share_id=record.status,
            ),
            timeout=10,
        )


class MirrorCohortIdPipelineRunImport:
    """Writes records to acme.pipelines.v1.PipelineRunImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_import_service_pb2_grpc.PipelineRunImportServiceStub(channel)

    @retry_transient
    async def forward(self, record: MirrorCohortIdRecord) -> None:
        await self.stub.RetryPipelineRunImport(
            pipelines_v1_pipeline_run_import_service_pb2.RetryPipelineRunImportRequest(
                pipeline_run_id=record.cohort_id,
                details=pipelines_v1_pipeline_run_import_service_pb2.RetryPipelineRunImportRequest.Details(
                    initiated_by=record.reference_id,
                    step=record.status,
                ),
            ),
            timeout=10,
        )


class MirrorCohortIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: MirrorCohortIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def mirror_cohort_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.CohortApprovalService/RecallCohort and hands what it keeps to the sink of its kind."""
    reader = analytics_v1_cohort_approval_service_pb2_grpc.CohortApprovalServiceStub(channel)
    found = await reader.RecallCohort(
        analytics_v1_cohort_approval_service_pb2.RecallCohortRequest(cohort_id="live-mirror-cohort-id"),
        timeout=10,
    )
    record = MirrorCohortIdRecord(
        correlation_id=found.result.correlation_id,
        status=found.result.status,
        cohort_id=found.cohort.cohort_id,
        reference_id=found.outcome.reference_id,
    )
    await deliver_mirror_cohort_id(channel, "pipeline-run-import", record)


async def deliver_mirror_cohort_id(channel: grpc.aio.Channel, kind: str, record: MirrorCohortIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: MirrorCohortIdSink = MirrorCohortIdLogOnly()
    if kind == "data-share-validation":
        sink = MirrorCohortIdDataShareValidation(channel)
    elif kind == "pipeline-run-import":
        sink = MirrorCohortIdPipelineRunImport(channel)
    await sink.forward(record)
