"""Hand off model versions timezone: reads acme.modelregistry.v1.ModelVersionQueryService/SummarizeModelVersions and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import household_approval_service_pb2 as customers_v1_household_approval_service_pb2
from acme.customers.v1 import household_approval_service_pb2_grpc as customers_v1_household_approval_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_query_service_pb2 as lineage_v1_lineage_edge_query_service_pb2
from acme.lineage.v1 import lineage_edge_query_service_pb2_grpc as lineage_v1_lineage_edge_query_service_pb2_grpc
from acme.modelregistry.v1 import model_version_query_service_pb2 as modelregistry_v1_model_version_query_service_pb2
from acme.modelregistry.v1 import (
    model_version_query_service_pb2_grpc as modelregistry_v1_model_version_query_service_pb2_grpc,
)
from acme.routing.v1 import route_service_pb2 as routing_v1_route_service_pb2
from acme.routing.v1 import route_service_pb2_grpc as routing_v1_route_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HandOffModelVersionsTimezoneRecord:
    """What hand_off_model_versions_timezone keeps of each SummarizeModelVersions response."""

    timezone: str
    report_id: str


class HandOffModelVersionsTimezoneWriter(Protocol):
    """Where hand_off_model_versions_timezone hands each record."""

    async def apply(self, record: HandOffModelVersionsTimezoneRecord) -> None: ...


class HandOffModelVersionsTimezoneRoute:
    """Sends records to acme.routing.v1.RouteService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = routing_v1_route_service_pb2_grpc.RouteServiceStub(channel)

    @retry_transient
    async def apply(self, record: HandOffModelVersionsTimezoneRecord) -> None:
        await self.stub.SearchRoutes(
            routing_v1_route_service_pb2.SearchRoutesRequest(
                filter=routing_v1_route_service_pb2.SearchRoutesRequest.Filter(owner_id=record.timezone),
                page=common_v1_paging_pb2.PageRequest(page_token=record.report_id),
            ),
            timeout=10,
        )


class HandOffModelVersionsTimezoneLineageEdgeQuery:
    """Writes records to acme.lineage.v1.LineageEdgeQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_query_service_pb2_grpc.LineageEdgeQueryServiceStub(channel)

    async def apply(self, record: HandOffModelVersionsTimezoneRecord) -> None:
        await self.stub.BrowseLineageEdges(
            lineage_v1_lineage_edge_query_service_pb2.BrowseLineageEdgesRequest(
                order_by=record.report_id,
                filter=lineage_v1_lineage_edge_query_service_pb2.BrowseLineageEdgesRequest.Filter(
                    query=record.timezone,
                ),
            ),
            timeout=10,
        )


class HandOffModelVersionsTimezoneHouseholdApproval:
    """Hands records to acme.customers.v1.HouseholdApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_approval_service_pb2_grpc.HouseholdApprovalServiceStub(channel)

    @retry_transient
    async def apply(self, record: HandOffModelVersionsTimezoneRecord) -> None:
        await self.stub.GetHouseholdApprovalStatus(
            customers_v1_household_approval_service_pb2.GetHouseholdApprovalStatusRequest(
                household_id=record.report_id,
            ),
            timeout=10,
        )


class HandOffModelVersionsTimezoneLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: HandOffModelVersionsTimezoneRecord) -> None:
        log.info("no sink for record %s", record.timezone)


async def hand_off_model_versions_timezone(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionQueryService/SummarizeModelVersions and hands what it keeps to the
    sink of its kind.
    """
    upstream = modelregistry_v1_model_version_query_service_pb2_grpc.ModelVersionQueryServiceStub(channel)
    reply = await upstream.SummarizeModelVersions(
        modelregistry_v1_model_version_query_service_pb2.SummarizeModelVersionsRequest(model_version_id="current-hand-off-model-versions-timezone"),
        timeout=10,
    )
    row = HandOffModelVersionsTimezoneRecord(
        timezone=reply.period.timezone,
        report_id=reply.report_id,
    )
    await dispatch_hand_off_model_versions_timezone(channel, "route", row)


async def dispatch_hand_off_model_versions_timezone(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffModelVersionsTimezoneRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = HandOffModelVersionsTimezoneLogOnly().apply
    if kind == "route":
        write = HandOffModelVersionsTimezoneRoute(channel).apply
    elif kind == "lineage-edge-query":
        write = HandOffModelVersionsTimezoneLineageEdgeQuery(channel).apply
    elif kind == "household-approval":
        write = HandOffModelVersionsTimezoneHouseholdApproval(channel).apply
    await write(record)
