"""Backfill dashboard rules notes: reads acme.metrics.v1.DashboardValidationService/GetDashboardRules and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.contracts.v1 import contract_service_pb2 as contracts_v1_contract_service_pb2
from acme.contracts.v1 import contract_service_pb2_grpc as contracts_v1_contract_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_reporting_service_pb2 as lineage_v1_lineage_edge_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_edge_reporting_service_pb2_grpc as lineage_v1_lineage_edge_reporting_service_pb2_grpc,
)
from acme.metrics.v1 import dashboard_validation_service_pb2 as metrics_v1_dashboard_validation_service_pb2
from acme.metrics.v1 import dashboard_validation_service_pb2_grpc as metrics_v1_dashboard_validation_service_pb2_grpc
from acme.venues.v1 import venue_query_service_pb2 as venues_v1_venue_query_service_pb2
from acme.venues.v1 import venue_query_service_pb2_grpc as venues_v1_venue_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillDashboardRulesNotesRecord:
    """What backfill_dashboard_rules_notes keeps of each GetDashboardRules response."""

    notes: str
    message: str
    status: str
    correlation_id: str


class BackfillDashboardRulesNotesSink(Protocol):
    """Where backfill_dashboard_rules_notes hands each record."""

    async def deliver(self, record: BackfillDashboardRulesNotesRecord) -> None: ...


class BackfillDashboardRulesNotesContract:
    """Sends records to acme.contracts.v1.ContractService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = contracts_v1_contract_service_pb2_grpc.ContractServiceStub(channel)

    async def deliver(self, record: BackfillDashboardRulesNotesRecord) -> None:
        await self.stub.ListContracts(
            contracts_v1_contract_service_pb2.ListContractsRequest(
                filter=contracts_v1_contract_service_pb2.ListContractsRequest.Filter(
                    owner_id=record.message,
                    region=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
            ),
            timeout=30,
        )


class BackfillDashboardRulesNotesVenueQuery:
    """Hands records to acme.venues.v1.VenueQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = venues_v1_venue_query_service_pb2_grpc.VenueQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: BackfillDashboardRulesNotesRecord) -> None:
        await self.stub.SuggestVenues(
            venues_v1_venue_query_service_pb2.SuggestVenuesRequest(
                filter=venues_v1_venue_query_service_pb2.SuggestVenuesRequest.Filter(owner_id=record.notes),
            ),
            timeout=30,
        )


class BackfillDashboardRulesNotesLineageEdgeReporting:
    """Passes records to acme.lineage.v1.LineageEdgeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_reporting_service_pb2_grpc.LineageEdgeReportingServiceStub(channel)

    async def deliver(self, record: BackfillDashboardRulesNotesRecord) -> None:
        await self.stub.ShareLineageEdgeReport(
            lineage_v1_lineage_edge_reporting_service_pb2.ShareLineageEdgeReportRequest(
                details=lineage_v1_lineage_edge_reporting_service_pb2.ShareLineageEdgeReportRequest.Details(
                    channel=record.notes,
                ),
                lineage_edge_id=record.correlation_id,
            ),
            timeout=30,
        )


async def backfill_dashboard_rules_notes(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.DashboardValidationService/GetDashboardRules and hands what it keeps to the sink of its
    kind.
    """
    upstream = metrics_v1_dashboard_validation_service_pb2_grpc.DashboardValidationServiceStub(channel)
    got = await upstream.GetDashboardRules(
        metrics_v1_dashboard_validation_service_pb2.GetDashboardRulesRequest(dashboard_id="live-backfill-dashboard-rules-notes"),
        timeout=30,
    )
    row = BackfillDashboardRulesNotesRecord(
        notes=got.dashboard.notes,
        message=got.result.message,
        status=got.result.status,
        correlation_id=normalize(got.result.correlation_id),
    )
    await act_on_backfill_dashboard_rules_notes(channel, "lineage-edge-reporting", row)


async def act_on_backfill_dashboard_rules_notes(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillDashboardRulesNotesRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "contract": lambda: BackfillDashboardRulesNotesContract(channel).deliver(record),
        "venue-query": lambda: BackfillDashboardRulesNotesVenueQuery(channel).deliver(record),
        "lineage-edge-reporting": lambda: BackfillDashboardRulesNotesLineageEdgeReporting(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
