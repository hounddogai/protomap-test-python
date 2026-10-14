"""Backfill funnel approval status: reads acme.analytics.v1.FunnelApprovalService/CommentFunnelApproval and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_approval_service_pb2 as analytics_v1_funnel_approval_service_pb2
from acme.analytics.v1 import funnel_approval_service_pb2_grpc as analytics_v1_funnel_approval_service_pb2_grpc
from acme.customers.v1 import (
    consent_record_calculation_service_pb2 as customers_v1_consent_record_calculation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_calculation_service_pb2_grpc as customers_v1_consent_record_calculation_service_pb2_grpc,
)
from acme.telehealth.v1 import video_visit_service_pb2 as telehealth_v1_video_visit_service_pb2
from acme.telehealth.v1 import video_visit_service_pb2_grpc as telehealth_v1_video_visit_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class BackfillFunnelApprovalStatusRecord:
    """What backfill_funnel_approval_status keeps of each CommentFunnelApproval response."""

    status: str
    result_status: str
    funnel_id: str
    message: str


class BackfillFunnelApprovalStatusDestination(Protocol):
    """Where backfill_funnel_approval_status hands each record."""

    async def deliver(self, record: BackfillFunnelApprovalStatusRecord) -> None: ...


class BackfillFunnelApprovalStatusVideoVisit:
    """Sends records to acme.telehealth.v1.VideoVisitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_service_pb2_grpc.VideoVisitServiceStub(channel)

    async def deliver(self, record: BackfillFunnelApprovalStatusRecord) -> None:
        await self.stub.DeleteVideoVisit(
            telehealth_v1_video_visit_service_pb2.DeleteVideoVisitRequest(
                etag=record.result_status,
                reason=record.funnel_id,
                video_visit_id=record.status,
            ),
            timeout=30,
        )


class BackfillFunnelApprovalStatusConsentRecordCalculation:
    """Sends records to acme.customers.v1.ConsentRecordCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_calculation_service_pb2_grpc.ConsentRecordCalculationServiceStub(
            channel,
        )

    async def deliver(self, record: BackfillFunnelApprovalStatusRecord) -> None:
        await self.stub.GetConsentRecordRates(
            customers_v1_consent_record_calculation_service_pb2.GetConsentRecordRatesRequest(
                consent_record_id=record.result_status,
            ),
            timeout=30,
        )


async def backfill_funnel_approval_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.FunnelApprovalService/CommentFunnelApproval and hands what it keeps to the sink of
    its kind.
    """
    source = analytics_v1_funnel_approval_service_pb2_grpc.FunnelApprovalServiceStub(channel)
    response = await source.CommentFunnelApproval(
        analytics_v1_funnel_approval_service_pb2.CommentFunnelApprovalRequest(funnel_id="primary-backfill-funnel-approval-status"),
        timeout=30,
    )
    row = BackfillFunnelApprovalStatusRecord(
        status=response.outcome.status,
        result_status=normalize(response.result.status),
        funnel_id=normalize(response.funnel.funnel_id),
        message=response.outcome.message,
    )
    sinks: dict[str, BackfillFunnelApprovalStatusDestination] = {
        "video-visit": BackfillFunnelApprovalStatusVideoVisit(channel),
        "consent-record-calculation": BackfillFunnelApprovalStatusConsentRecordCalculation(channel),
    }
    await route_backfill_funnel_approval_status(row, "video-visit", sinks)


async def route_backfill_funnel_approval_status(
    record: BackfillFunnelApprovalStatusRecord,
    kind: str,
    sinks: dict[str,
    BackfillFunnelApprovalStatusDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.deliver(record)
