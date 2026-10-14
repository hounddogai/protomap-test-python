"""Route users id: reads acme.identity.v1.UserQueryService/FindUsers and hands what it keeps to the sink of its kind."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.datahub.v1 import workspace_gateway_service_pb2 as datahub_v1_workspace_gateway_service_pb2
from acme.datahub.v1 import workspace_gateway_service_pb2_grpc as datahub_v1_workspace_gateway_service_pb2_grpc
from acme.identity.v1 import user_query_service_pb2 as identity_v1_user_query_service_pb2
from acme.identity.v1 import user_query_service_pb2_grpc as identity_v1_user_query_service_pb2_grpc
from acme.metrics.v1 import metric_series_history_service_pb2 as metrics_v1_metric_series_history_service_pb2
from acme.metrics.v1 import metric_series_history_service_pb2_grpc as metrics_v1_metric_series_history_service_pb2_grpc
from acme.metrics.v1 import metrics_pb2 as metrics_v1_metrics_pb2
from acme.treasury.v1 import cash_position_query_service_pb2 as treasury_v1_cash_position_query_service_pb2
from acme.treasury.v1 import cash_position_query_service_pb2_grpc as treasury_v1_cash_position_query_service_pb2_grpc
from acme.venues.v1 import venue_query_service_pb2 as venues_v1_venue_query_service_pb2
from acme.venues.v1 import venue_query_service_pb2_grpc as venues_v1_venue_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RouteUsersIdRecord:
    """What route_users_id keeps of each FindUsers response."""

    correlation_id: str
    status: str
    message: str
    next_page_token: str


class RouteUsersIdTarget(Protocol):
    """Where route_users_id hands each record."""

    async def deliver(self, record: RouteUsersIdRecord) -> None: ...


class RouteUsersIdCashPositionQuery:
    """Writes records to acme.treasury.v1.CashPositionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = treasury_v1_cash_position_query_service_pb2_grpc.CashPositionQueryServiceStub(channel)

    async def deliver(self, record: RouteUsersIdRecord) -> None:
        await self.stub.BrowseCashPositions(
            treasury_v1_cash_position_query_service_pb2.BrowseCashPositionsRequest(
                order_by=record.correlation_id,
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
                filter=treasury_v1_cash_position_query_service_pb2.BrowseCashPositionsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=10,
        )


class RouteUsersIdMetricSeriesHistory:
    """Sends records to acme.metrics.v1.MetricSeriesHistoryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_history_service_pb2_grpc.MetricSeriesHistoryServiceStub(channel)

    async def deliver(self, record: RouteUsersIdRecord) -> None:
        await self.stub.AnnotateMetricSeriesVersion(
            metrics_v1_metric_series_history_service_pb2.AnnotateMetricSeriesVersionRequest(
                metric_series=metrics_v1_metrics_pb2.MetricSeries(name=record.correlation_id),
            ),
            timeout=10,
        )


class RouteUsersIdVenueQuery:
    """Sends records to acme.venues.v1.VenueQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = venues_v1_venue_query_service_pb2_grpc.VenueQueryServiceStub(channel)

    async def deliver(self, record: RouteUsersIdRecord) -> None:
        await self.stub.FindVenues(
            venues_v1_venue_query_service_pb2.FindVenuesRequest(
                filter=venues_v1_venue_query_service_pb2.FindVenuesRequest.Filter(owner_id=record.correlation_id),
            ),
            timeout=10,
        )


class RouteUsersIdWorkspaceGateway:
    """Passes records to acme.datahub.v1.WorkspaceGatewayService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_gateway_service_pb2_grpc.WorkspaceGatewayServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RouteUsersIdRecord) -> None:
        await self.stub.FetchWorkspaceView(
            datahub_v1_workspace_gateway_service_pb2.FetchWorkspaceViewRequest(
                workspace=datahub_v1_datahub_pb2.Workspace(subject=record.next_page_token),
                details=datahub_v1_workspace_gateway_service_pb2.FetchWorkspaceViewRequest.Details(
                    locale=record.message,
                    device=record.status,
                ),
            ),
            timeout=10,
        )


async def route_users_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.identity.v1.UserQueryService/FindUsers and hands what it keeps to the sink of its kind."""
    origin = identity_v1_user_query_service_pb2_grpc.UserQueryServiceStub(channel)
    got = await origin.FindUsers(
        identity_v1_user_query_service_pb2.FindUsersRequest(order_by="default-route-users-id"),
        timeout=10,
    )
    record = RouteUsersIdRecord(
        correlation_id=got.result.correlation_id,
        status=got.result.status,
        message=got.result.message,
        next_page_token=got.page_info.next_page_token,
    )
    sinks: dict[str, RouteUsersIdTarget] = {
        "cash-position-query": RouteUsersIdCashPositionQuery(channel),
        "metric-series-history": RouteUsersIdMetricSeriesHistory(channel),
        "venue-query": RouteUsersIdVenueQuery(channel),
        "workspace-gateway": RouteUsersIdWorkspaceGateway(channel),
    }
    await route_route_users_id(record, "venue-query", sinks)


async def route_route_users_id(record: RouteUsersIdRecord, kind: str, sinks: dict[str, RouteUsersIdTarget]) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].deliver(record)
