"""Route audit event status: reads acme.audit.v1.AuditEventService/CreateAuditEvent and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.audit.v1 import audit_event_service_pb2 as audit_v1_audit_event_service_pb2
from acme.audit.v1 import audit_event_service_pb2_grpc as audit_v1_audit_event_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_reporting_service_pb2 as lineage_v1_lineage_edge_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_edge_reporting_service_pb2_grpc as lineage_v1_lineage_edge_reporting_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2 as modelregistry_v1_deployment_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2_grpc as modelregistry_v1_deployment_calculation_service_pb2_grpc,
)
from acme.shows.v1 import show_calculation_service_pb2 as shows_v1_show_calculation_service_pb2
from acme.shows.v1 import show_calculation_service_pb2_grpc as shows_v1_show_calculation_service_pb2_grpc
from acme.shows.v1 import shows_pb2 as shows_v1_shows_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RouteAuditEventStatusRecord:
    """What route_audit_event_status keeps of each CreateAuditEvent response."""

    status: str
    kind: str
    source: str


class RouteAuditEventStatusDestination(Protocol):
    """Where route_audit_event_status hands each record."""

    async def push(self, record: RouteAuditEventStatusRecord) -> None: ...


class RouteAuditEventStatusLineageEdgeReporting:
    """Sends records to acme.lineage.v1.LineageEdgeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_reporting_service_pb2_grpc.LineageEdgeReportingServiceStub(channel)

    @retry_transient
    async def push(self, record: RouteAuditEventStatusRecord) -> None:
        await self.stub.ShareLineageEdgeReport(
            lineage_v1_lineage_edge_reporting_service_pb2.ShareLineageEdgeReportRequest(
                reason=record.source,
                details=lineage_v1_lineage_edge_reporting_service_pb2.ShareLineageEdgeReportRequest.Details(
                    template_id=record.kind,
                ),
                lineage_edge_id=record.status,
            ),
            timeout=5,
        )


class RouteAuditEventStatusShowCalculation:
    """Hands records to acme.shows.v1.ShowCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shows_v1_show_calculation_service_pb2_grpc.ShowCalculationServiceStub(channel)

    async def push(self, record: RouteAuditEventStatusRecord) -> None:
        await self.stub.EstimateShow(
            shows_v1_show_calculation_service_pb2.EstimateShowRequest(
                details=shows_v1_show_calculation_service_pb2.EstimateShowRequest.Details(currency_code=record.status),
                show_id=record.source,
                show=shows_v1_shows_pb2.Show(title=record.kind),
            ),
            timeout=5,
        )


class RouteAuditEventStatusDeploymentCalculation:
    """Writes records to acme.modelregistry.v1.DeploymentCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_calculation_service_pb2_grpc.DeploymentCalculationServiceStub(channel)

    async def push(self, record: RouteAuditEventStatusRecord) -> None:
        await self.stub.GetDeploymentRates(
            modelregistry_v1_deployment_calculation_service_pb2.GetDeploymentRatesRequest(
                deployment_id=record.kind,
            ),
            timeout=5,
        )


async def route_audit_event_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.audit.v1.AuditEventService/CreateAuditEvent and hands what it keeps to the sink of its kind."""
    origin = audit_v1_audit_event_service_pb2_grpc.AuditEventServiceStub(channel)
    got = await origin.CreateAuditEvent(
        audit_v1_audit_event_service_pb2.CreateAuditEventRequest(request_id="main-route-audit-event-status"),
        timeout=5,
    )
    entry = RouteAuditEventStatusRecord(
        status=got.result.status,
        kind=got.audit_event.kind,
        source=got.audit_event.source,
    )
    sinks: dict[str, RouteAuditEventStatusDestination] = {
        "lineage-edge-reporting": RouteAuditEventStatusLineageEdgeReporting(channel),
        "show-calculation": RouteAuditEventStatusShowCalculation(channel),
        "deployment-calculation": RouteAuditEventStatusDeploymentCalculation(channel),
    }
    await route_route_audit_event_status(entry, "show-calculation", sinks)


async def route_route_audit_event_status(
    record: RouteAuditEventStatusRecord,
    kind: str,
    sinks: dict[str,
    RouteAuditEventStatusDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.push(record)
