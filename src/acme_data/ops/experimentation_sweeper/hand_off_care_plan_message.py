"""Hand off care plan message: reads acme.careplans.v1.CarePlanQueryService/LookupCarePlan and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_query_service_pb2 as analytics_v1_funnel_query_service_pb2
from acme.analytics.v1 import funnel_query_service_pb2_grpc as analytics_v1_funnel_query_service_pb2_grpc
from acme.careplans.v1 import care_plan_query_service_pb2 as careplans_v1_care_plan_query_service_pb2
from acme.careplans.v1 import care_plan_query_service_pb2_grpc as careplans_v1_care_plan_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.labeling.v1 import annotation_query_service_pb2 as labeling_v1_annotation_query_service_pb2
from acme.labeling.v1 import annotation_query_service_pb2_grpc as labeling_v1_annotation_query_service_pb2_grpc
from acme.lineage.v1 import impact_approval_service_pb2 as lineage_v1_impact_approval_service_pb2
from acme.lineage.v1 import impact_approval_service_pb2_grpc as lineage_v1_impact_approval_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.recommendations.v1 import (
    interaction_approval_service_pb2 as recommendations_v1_interaction_approval_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2_grpc as recommendations_v1_interaction_approval_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HandOffCarePlanMessageRecord:
    """What hand_off_care_plan_message keeps of each LookupCarePlan response."""

    message: str
    correlation_id: str


class HandOffCarePlanMessageTarget(Protocol):
    """Where hand_off_care_plan_message hands each record."""

    async def forward(self, record: HandOffCarePlanMessageRecord) -> None: ...


class HandOffCarePlanMessageFunnelQuery:
    """Sends records to acme.analytics.v1.FunnelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_query_service_pb2_grpc.FunnelQueryServiceStub(channel)

    async def forward(self, record: HandOffCarePlanMessageRecord) -> None:
        await self.stub.LookupFunnel(
            analytics_v1_funnel_query_service_pb2.LookupFunnelRequest(
                funnel_id=record.correlation_id,
            ),
            timeout=5,
        )


class HandOffCarePlanMessageImpactApproval:
    """Passes records to acme.lineage.v1.ImpactApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_approval_service_pb2_grpc.ImpactApprovalServiceStub(channel)

    async def forward(self, record: HandOffCarePlanMessageRecord) -> None:
        await self.stub.ApproveImpact(
            lineage_v1_impact_approval_service_pb2.ApproveImpactRequest(
                reason=record.message,
                impact=lineage_v1_lineage_pb2.Impact(impact_id=record.correlation_id),
            ),
            timeout=5,
        )


class HandOffCarePlanMessageInteractionApproval:
    """Writes records to acme.recommendations.v1.InteractionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_approval_service_pb2_grpc.InteractionApprovalServiceStub(channel)

    async def forward(self, record: HandOffCarePlanMessageRecord) -> None:
        await self.stub.ApproveInteraction(
            recommendations_v1_interaction_approval_service_pb2.ApproveInteractionRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(
                    correlation_id=record.correlation_id,
                    source=record.message,
                ),
            ),
            timeout=5,
        )


class HandOffCarePlanMessageAnnotationQuery:
    """Writes records to acme.labeling.v1.AnnotationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_query_service_pb2_grpc.AnnotationQueryServiceStub(channel)

    async def forward(self, record: HandOffCarePlanMessageRecord) -> None:
        await self.stub.BrowseAnnotations(
            labeling_v1_annotation_query_service_pb2.BrowseAnnotationsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=5,
        )


class HandOffCarePlanMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: HandOffCarePlanMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def hand_off_care_plan_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.careplans.v1.CarePlanQueryService/LookupCarePlan and hands what it keeps to the sink of its kind."""
    upstream = careplans_v1_care_plan_query_service_pb2_grpc.CarePlanQueryServiceStub(channel)
    response = await upstream.LookupCarePlan(
        careplans_v1_care_plan_query_service_pb2.LookupCarePlanRequest(care_plan_id="main-hand-off-care-plan-message"),
        timeout=5,
    )
    record = HandOffCarePlanMessageRecord(
        message=response.result.message,
        correlation_id=response.result.correlation_id,
    )
    await deliver_hand_off_care_plan_message(channel, "interaction-approval", record)


async def deliver_hand_off_care_plan_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffCarePlanMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: HandOffCarePlanMessageTarget = HandOffCarePlanMessageLogOnly()
    if kind == "funnel-query":
        sink = HandOffCarePlanMessageFunnelQuery(channel)
    elif kind == "impact-approval":
        sink = HandOffCarePlanMessageImpactApproval(channel)
    elif kind == "interaction-approval":
        sink = HandOffCarePlanMessageInteractionApproval(channel)
    elif kind == "annotation-query":
        sink = HandOffCarePlanMessageAnnotationQuery(channel)
    await sink.forward(record)
