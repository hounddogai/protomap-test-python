"""Export notebook report status: reads acme.datahub.v1.NotebookReportingService/ShareNotebookReport and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import notebook_reporting_service_pb2 as datahub_v1_notebook_reporting_service_pb2
from acme.datahub.v1 import notebook_reporting_service_pb2_grpc as datahub_v1_notebook_reporting_service_pb2_grpc
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.recommendations.v1 import (
    interaction_approval_service_pb2 as recommendations_v1_interaction_approval_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2_grpc as recommendations_v1_interaction_approval_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2
from acme.recruiting.v1 import job_opening_query_service_pb2 as recruiting_v1_job_opening_query_service_pb2
from acme.recruiting.v1 import job_opening_query_service_pb2_grpc as recruiting_v1_job_opening_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportNotebookReportStatusRecord:
    """What export_notebook_report_status keeps of each ShareNotebookReport response."""

    status: str
    notebook_id: str
    notes: str


class ExportNotebookReportStatusTarget(Protocol):
    """Where export_notebook_report_status hands each record."""

    async def apply(self, record: ExportNotebookReportStatusRecord) -> None: ...


class ExportNotebookReportStatusMediaAssetCalculation:
    """Passes records to acme.media.v1.MediaAssetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)

    async def apply(self, record: ExportNotebookReportStatusRecord) -> None:
        await self.stub.GetMediaAssetRates(
            media_v1_media_asset_calculation_service_pb2.GetMediaAssetRatesRequest(
                media_asset_id=record.notebook_id,
            ),
            timeout=10,
        )


class ExportNotebookReportStatusJobOpeningQuery:
    """Passes records to acme.recruiting.v1.JobOpeningQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recruiting_v1_job_opening_query_service_pb2_grpc.JobOpeningQueryServiceStub(channel)

    async def apply(self, record: ExportNotebookReportStatusRecord) -> None:
        await self.stub.SuggestJobOpenings(
            recruiting_v1_job_opening_query_service_pb2.SuggestJobOpeningsRequest(
                order_by=record.status,
            ),
            timeout=10,
        )


class ExportNotebookReportStatusInteractionApproval:
    """Writes records to acme.recommendations.v1.InteractionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_approval_service_pb2_grpc.InteractionApprovalServiceStub(channel)

    async def apply(self, record: ExportNotebookReportStatusRecord) -> None:
        await self.stub.RecallInteraction(
            recommendations_v1_interaction_approval_service_pb2.RecallInteractionRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(correlation_id=record.notebook_id),
            ),
            timeout=10,
        )


async def export_notebook_report_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.NotebookReportingService/ShareNotebookReport and hands what it keeps to the sink of its
    kind.
    """
    upstream = datahub_v1_notebook_reporting_service_pb2_grpc.NotebookReportingServiceStub(channel)
    got = await upstream.ShareNotebookReport(
        datahub_v1_notebook_reporting_service_pb2.ShareNotebookReportRequest(notebook_id="live-export-notebook-report-status"),
        timeout=10,
    )
    record = ExportNotebookReportStatusRecord(
        status=got.result.status,
        notebook_id=got.notebook.notebook_id,
        notes=normalize(got.notebook.notes),
    )
    sinks: list[ExportNotebookReportStatusTarget] = [
        ExportNotebookReportStatusMediaAssetCalculation(channel),
        ExportNotebookReportStatusJobOpeningQuery(channel),
        ExportNotebookReportStatusInteractionApproval(channel),
    ]
    await sinks[2].apply(record)
