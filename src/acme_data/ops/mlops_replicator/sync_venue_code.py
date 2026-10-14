"""Sync venue code: reads acme.venues.v1.VenueService/UpdateVenue and hands what it keeps to the sink of its kind."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import (
    analytics_report_approval_service_pb2 as analytics_v1_analytics_report_approval_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2_grpc as analytics_v1_analytics_report_approval_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.pipelines.v1 import pipeline_step_validation_service_pb2 as pipelines_v1_pipeline_step_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_validation_service_pb2_grpc as pipelines_v1_pipeline_step_validation_service_pb2_grpc,
)
from acme.telehealth.v1 import video_visit_calculation_service_pb2 as telehealth_v1_video_visit_calculation_service_pb2
from acme.telehealth.v1 import (
    video_visit_calculation_service_pb2_grpc as telehealth_v1_video_visit_calculation_service_pb2_grpc,
)
from acme.venues.v1 import venue_service_pb2 as venues_v1_venue_service_pb2
from acme.venues.v1 import venue_service_pb2_grpc as venues_v1_venue_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncVenueCodeRecord:
    """What sync_venue_code keeps of each UpdateVenue response."""

    code: str
    status: str
    name: str


class SyncVenueCodeTarget(Protocol):
    """Where sync_venue_code hands each record."""

    async def write(self, record: SyncVenueCodeRecord) -> None: ...


class SyncVenueCodeDataSchemaApproval:
    """Writes records to acme.datasets.v1.DataSchemaApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)

    @retry_transient
    async def write(self, record: SyncVenueCodeRecord) -> None:
        await self.stub.CommentDataSchemaApproval(
            datasets_v1_data_schema_approval_service_pb2.CommentDataSchemaApprovalRequest(
                data_schema=datasets_v1_datasets_pb2.DataSchema(name=record.code),
            ),
            timeout=5,
        )


class SyncVenueCodePipelineStepValidation:
    """Passes records to acme.pipelines.v1.PipelineStepValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_validation_service_pb2_grpc.PipelineStepValidationServiceStub(channel)

    async def write(self, record: SyncVenueCodeRecord) -> None:
        await self.stub.ScorePipelineStep(
            pipelines_v1_pipeline_step_validation_service_pb2.ScorePipelineStepRequest(
                details=pipelines_v1_pipeline_step_validation_service_pb2.ScorePipelineStepRequest.Details(
                    currency_code=record.code,
                ),
                pipeline_step_id=record.status,
            ),
            timeout=5,
        )


class SyncVenueCodeAnalyticsReportApproval:
    """Hands records to acme.analytics.v1.AnalyticsReportApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_approval_service_pb2_grpc.AnalyticsReportApprovalServiceStub(channel)

    @retry_transient
    async def write(self, record: SyncVenueCodeRecord) -> None:
        await self.stub.ListPendingAnalyticsReports(
            analytics_v1_analytics_report_approval_service_pb2.ListPendingAnalyticsReportsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
            ),
            timeout=5,
        )


class SyncVenueCodeVideoVisitCalculation:
    """Sends records to acme.telehealth.v1.VideoVisitCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_calculation_service_pb2_grpc.VideoVisitCalculationServiceStub(channel)

    async def write(self, record: SyncVenueCodeRecord) -> None:
        await self.stub.CompareVideoVisitOptions(
            telehealth_v1_video_visit_calculation_service_pb2.CompareVideoVisitOptionsRequest(
                details=telehealth_v1_video_visit_calculation_service_pb2.CompareVideoVisitOptionsRequest.Details(
                    currency_code=record.code,
                ),
            ),
            timeout=5,
        )


async def sync_venue_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.venues.v1.VenueService/UpdateVenue and hands what it keeps to the sink of its kind."""
    origin = venues_v1_venue_service_pb2_grpc.VenueServiceStub(channel)
    reply = await origin.UpdateVenue(venues_v1_venue_service_pb2.UpdateVenueRequest(), timeout=5)
    item = SyncVenueCodeRecord(
        code=normalize(reply.venue.code),
        status=normalize(reply.result.status),
        name=reply.venue.name,
    )
    sinks: dict[str, SyncVenueCodeTarget] = {
        "data-schema-approval": SyncVenueCodeDataSchemaApproval(channel),
        "pipeline-step-validation": SyncVenueCodePipelineStepValidation(channel),
        "analytics-report-approval": SyncVenueCodeAnalyticsReportApproval(channel),
        "video-visit-calculation": SyncVenueCodeVideoVisitCalculation(channel),
    }
    await route_sync_venue_code(item, "pipeline-step-validation", sinks)


async def route_sync_venue_code(record: SyncVenueCodeRecord, kind: str, sinks: dict[str, SyncVenueCodeTarget]) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].write(record)
