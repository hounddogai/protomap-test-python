"""Backfill video visit message: reads acme.telehealth.v1.VideoVisitService/DeleteVideoVisit and hands what it keeps
to acme.lineage.v1.ImpactReportingService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.lineage.v1 import impact_reporting_service_pb2 as lineage_v1_impact_reporting_service_pb2
from acme.lineage.v1 import impact_reporting_service_pb2_grpc as lineage_v1_impact_reporting_service_pb2_grpc
from acme.telehealth.v1 import video_visit_service_pb2 as telehealth_v1_video_visit_service_pb2
from acme.telehealth.v1 import video_visit_service_pb2_grpc as telehealth_v1_video_visit_service_pb2_grpc


@dataclass(frozen=True)
class BackfillVideoVisitMessageRecord:
    """What backfill_video_visit_message keeps of each DeleteVideoVisit response."""

    message: str
    status: str


class BackfillVideoVisitMessageImpactReporting:
    """Writes records to acme.lineage.v1.ImpactReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_reporting_service_pb2_grpc.ImpactReportingServiceStub(channel)

    async def push(self, record: BackfillVideoVisitMessageRecord) -> None:
        await self.stub.FetchImpactReport(
            lineage_v1_impact_reporting_service_pb2.FetchImpactReportRequest(
                impact_id=record.message,
            ),
            timeout=30,
        )


async def backfill_video_visit_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.telehealth.v1.VideoVisitService/DeleteVideoVisit and hands what it keeps to
    acme.lineage.v1.ImpactReportingService.
    """
    origin = telehealth_v1_video_visit_service_pb2_grpc.VideoVisitServiceStub(channel)
    response = await origin.DeleteVideoVisit(
        telehealth_v1_video_visit_service_pb2.DeleteVideoVisitRequest(video_visit_id="live-backfill-video-visit-message"),
        timeout=30,
    )
    item = BackfillVideoVisitMessageRecord(
        message=response.result.message,
        status=response.result.status,
    )
    await BackfillVideoVisitMessageImpactReporting(channel).push(item)
