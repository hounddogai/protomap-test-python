"""Propagate impact report id: reads acme.lineage.v1.ImpactReportingService/ShareImpactReport and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2 as analytics_v1_funnel_calculation_service_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2_grpc as analytics_v1_funnel_calculation_service_pb2_grpc
from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2 as datahub_v1_workspace_workflow_service_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2_grpc as datahub_v1_workspace_workflow_service_pb2_grpc
from acme.lineage.v1 import impact_reporting_service_pb2 as lineage_v1_impact_reporting_service_pb2
from acme.lineage.v1 import impact_reporting_service_pb2_grpc as lineage_v1_impact_reporting_service_pb2_grpc
from acme.venues.v1 import venue_validation_service_pb2 as venues_v1_venue_validation_service_pb2
from acme.venues.v1 import venue_validation_service_pb2_grpc as venues_v1_venue_validation_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PropagateImpactReportIdRecord:
    """What propagate_impact_report_id keeps of each ShareImpactReport response."""

    correlation_id: str
    subject: str


class PropagateImpactReportIdSink(Protocol):
    """Where propagate_impact_report_id hands each record."""

    async def forward(self, record: PropagateImpactReportIdRecord) -> None: ...


class PropagateImpactReportIdVenueValidation:
    """Writes records to acme.venues.v1.VenueValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = venues_v1_venue_validation_service_pb2_grpc.VenueValidationServiceStub(channel)

    async def forward(self, record: PropagateImpactReportIdRecord) -> None:
        await self.stub.NormalizeVenue(
            venues_v1_venue_validation_service_pb2.NormalizeVenueRequest(
                reason=record.correlation_id,
            ),
            timeout=15,
        )


class PropagateImpactReportIdWorkspaceWorkflow:
    """Passes records to acme.datahub.v1.WorkspaceWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_workflow_service_pb2_grpc.WorkspaceWorkflowServiceStub(channel)

    @retry_transient
    async def forward(self, record: PropagateImpactReportIdRecord) -> None:
        await self.stub.CancelWorkspaceWorkflow(
            datahub_v1_workspace_workflow_service_pb2.CancelWorkspaceWorkflowRequest(
                workspace=datahub_v1_datahub_pb2.Workspace(workspace_id=record.correlation_id),
            ),
            timeout=15,
        )


class PropagateImpactReportIdFunnelCalculation:
    """Sends records to acme.analytics.v1.FunnelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_calculation_service_pb2_grpc.FunnelCalculationServiceStub(channel)

    async def forward(self, record: PropagateImpactReportIdRecord) -> None:
        await self.stub.CalculateFunnel(
            analytics_v1_funnel_calculation_service_pb2.CalculateFunnelRequest(
                funnel=analytics_v1_analytics_pb2.Funnel(funnel_id=record.subject),
                details=analytics_v1_funnel_calculation_service_pb2.CalculateFunnelRequest.Details(
                    currency_code=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class PropagateImpactReportIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: PropagateImpactReportIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def propagate_impact_report_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.ImpactReportingService/ShareImpactReport and hands what it keeps to the sink of its
    kind.
    """
    upstream = lineage_v1_impact_reporting_service_pb2_grpc.ImpactReportingServiceStub(channel)
    response = await upstream.ShareImpactReport(
        lineage_v1_impact_reporting_service_pb2.ShareImpactReportRequest(reason="live-propagate-impact-report-id"),
        timeout=15,
    )
    row = PropagateImpactReportIdRecord(
        correlation_id=response.result.correlation_id,
        subject=response.impact.subject,
    )
    await dispatch_propagate_impact_report_id(channel, "venue-validation", row)


async def dispatch_propagate_impact_report_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateImpactReportIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PropagateImpactReportIdLogOnly().forward
    if kind == "venue-validation":
        write = PropagateImpactReportIdVenueValidation(channel).forward
    elif kind == "workspace-workflow":
        write = PropagateImpactReportIdWorkspaceWorkflow(channel).forward
    elif kind == "funnel-calculation":
        write = PropagateImpactReportIdFunnelCalculation(channel).forward
    await write(record)
