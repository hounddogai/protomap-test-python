"""Copy analytics event id: reads acme.analytics.v1.AnalyticsEventApprovalService/RejectAnalyticsEvent and hands
what it keeps to acme.sponsorships.v1.SponsorService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.analytics.v1 import analytics_event_approval_service_pb2 as analytics_v1_analytics_event_approval_service_pb2
from acme.analytics.v1 import (
    analytics_event_approval_service_pb2_grpc as analytics_v1_analytics_event_approval_service_pb2_grpc,
)
from acme.sponsorships.v1 import sponsor_service_pb2 as sponsorships_v1_sponsor_service_pb2
from acme.sponsorships.v1 import sponsor_service_pb2_grpc as sponsorships_v1_sponsor_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CopyAnalyticsEventIdRecord:
    """What copy_analytics_event_id keeps of each RejectAnalyticsEvent response."""

    reference_id: str
    message: str


class CopyAnalyticsEventIdSponsor:
    """Writes records to acme.sponsorships.v1.SponsorService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = sponsorships_v1_sponsor_service_pb2_grpc.SponsorServiceStub(channel)

    async def send(self, record: CopyAnalyticsEventIdRecord) -> None:
        await self.stub.GetSponsor(
            sponsorships_v1_sponsor_service_pb2.GetSponsorRequest(
                sponsor_id=record.reference_id,
            ),
            timeout=30,
        )


async def copy_analytics_event_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.AnalyticsEventApprovalService/RejectAnalyticsEvent and hands what it keeps to
    acme.sponsorships.v1.SponsorService.
    """
    origin = analytics_v1_analytics_event_approval_service_pb2_grpc.AnalyticsEventApprovalServiceStub(channel)
    got = await origin.RejectAnalyticsEvent(
        analytics_v1_analytics_event_approval_service_pb2.RejectAnalyticsEventRequest(reason="current-copy-analytics-event-id"),
        timeout=30,
    )
    record = CopyAnalyticsEventIdRecord(
        reference_id=normalize(got.outcome.reference_id),
        message=normalize(got.result.message),
    )
    await CopyAnalyticsEventIdSponsor(channel).send(record)
