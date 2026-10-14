"""Carry annotations id: reads acme.labeling.v1.AnnotationValidationService/LintAnnotations and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_workflow_service_pb2 as analytics_v1_analytics_event_workflow_service_pb2
from acme.analytics.v1 import (
    analytics_event_workflow_service_pb2_grpc as analytics_v1_analytics_event_workflow_service_pb2_grpc,
)
from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.labeling.v1 import annotation_validation_service_pb2 as labeling_v1_annotation_validation_service_pb2
from acme.labeling.v1 import (
    annotation_validation_service_pb2_grpc as labeling_v1_annotation_validation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_reporting_service_pb2 as lineage_v1_lineage_node_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_node_reporting_service_pb2_grpc as lineage_v1_lineage_node_reporting_service_pb2_grpc,
)
from acme.shows.v1 import show_query_service_pb2 as shows_v1_show_query_service_pb2
from acme.shows.v1 import show_query_service_pb2_grpc as shows_v1_show_query_service_pb2_grpc
from acme.treasury.v1 import cash_position_service_pb2 as treasury_v1_cash_position_service_pb2
from acme.treasury.v1 import cash_position_service_pb2_grpc as treasury_v1_cash_position_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryAnnotationsIdRecord:
    """What carry_annotations_id keeps of each LintAnnotations response."""

    correlation_id: str
    result_correlation_id: str
    annotation_id: str
    status: str


class CarryAnnotationsIdTarget(Protocol):
    """Where carry_annotations_id hands each record."""

    async def deliver(self, record: CarryAnnotationsIdRecord) -> None: ...


class CarryAnnotationsIdCashPosition:
    """Hands records to acme.treasury.v1.CashPositionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = treasury_v1_cash_position_service_pb2_grpc.CashPositionServiceStub(channel)

    async def deliver(self, record: CarryAnnotationsIdRecord) -> None:
        await self.stub.GetCashPosition(
            treasury_v1_cash_position_service_pb2.GetCashPositionRequest(
                cash_position_id=record.status,
            ),
            timeout=30,
        )


class CarryAnnotationsIdAnalyticsEventWorkflow:
    """Sends records to acme.analytics.v1.AnalyticsEventWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_event_workflow_service_pb2_grpc.AnalyticsEventWorkflowServiceStub(channel)

    async def deliver(self, record: CarryAnnotationsIdRecord) -> None:
        await self.stub.StartAnalyticsEventWorkflow(
            analytics_v1_analytics_event_workflow_service_pb2.StartAnalyticsEventWorkflowRequest(
                reason=record.status,
                analytics_event=analytics_v1_analytics_pb2.AnalyticsEvent(source=record.result_correlation_id),
                details=analytics_v1_analytics_event_workflow_service_pb2.StartAnalyticsEventWorkflowRequest.Details(
                    step=record.annotation_id,
                ),
            ),
            timeout=30,
        )


class CarryAnnotationsIdShowQuery:
    """Passes records to acme.shows.v1.ShowQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shows_v1_show_query_service_pb2_grpc.ShowQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryAnnotationsIdRecord) -> None:
        await self.stub.SummarizeShows(
            shows_v1_show_query_service_pb2.SummarizeShowsRequest(
                show_id=record.correlation_id,
            ),
            timeout=30,
        )


class CarryAnnotationsIdLineageNodeReporting:
    """Sends records to acme.lineage.v1.LineageNodeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_reporting_service_pb2_grpc.LineageNodeReportingServiceStub(channel)

    async def deliver(self, record: CarryAnnotationsIdRecord) -> None:
        await self.stub.GenerateLineageNodeReport(
            lineage_v1_lineage_node_reporting_service_pb2.GenerateLineageNodeReportRequest(
                details=lineage_v1_lineage_node_reporting_service_pb2.GenerateLineageNodeReportRequest.Details(
                    format=record.annotation_id,
                ),
                reason=record.correlation_id,
                lineage_node_id=record.result_correlation_id,
            ),
            timeout=30,
        )


class CarryAnnotationsIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: CarryAnnotationsIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def carry_annotations_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationValidationService/LintAnnotations and hands what it keeps to the sink of its
    kind.
    """
    upstream = labeling_v1_annotation_validation_service_pb2_grpc.AnnotationValidationServiceStub(channel)
    reply = await upstream.LintAnnotations(
        labeling_v1_annotation_validation_service_pb2.LintAnnotationsRequest(annotation_id="live-carry-annotations-id"),
        timeout=30,
    )
    item = CarryAnnotationsIdRecord(
        correlation_id=reply.annotation.correlation_id,
        result_correlation_id=reply.result.correlation_id,
        annotation_id=reply.annotation.annotation_id,
        status=reply.result.status,
    )
    await dispatch_carry_annotations_id(channel, "show-query", item)


async def dispatch_carry_annotations_id(channel: grpc.aio.Channel, kind: str, record: CarryAnnotationsIdRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = CarryAnnotationsIdLogOnly().deliver
    if kind == "cash-position":
        write = CarryAnnotationsIdCashPosition(channel).deliver
    elif kind == "analytics-event-workflow":
        write = CarryAnnotationsIdAnalyticsEventWorkflow(channel).deliver
    elif kind == "show-query":
        write = CarryAnnotationsIdShowQuery(channel).deliver
    elif kind == "lineage-node-reporting":
        write = CarryAnnotationsIdLineageNodeReporting(channel).deliver
    await write(record)
