"""Settle dashboard number: reads acme.metrics.v1.DashboardAdminService/TransferDashboard and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import data_share_query_service_pb2 as datahub_v1_data_share_query_service_pb2
from acme.datahub.v1 import data_share_query_service_pb2_grpc as datahub_v1_data_share_query_service_pb2_grpc
from acme.datahub.v1 import notebook_integration_service_pb2 as datahub_v1_notebook_integration_service_pb2
from acme.datahub.v1 import notebook_integration_service_pb2_grpc as datahub_v1_notebook_integration_service_pb2_grpc
from acme.forecasting.v1 import demand_forecast_service_pb2 as forecasting_v1_demand_forecast_service_pb2
from acme.forecasting.v1 import demand_forecast_service_pb2_grpc as forecasting_v1_demand_forecast_service_pb2_grpc
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.metrics.v1 import dashboard_admin_service_pb2 as metrics_v1_dashboard_admin_service_pb2
from acme.metrics.v1 import dashboard_admin_service_pb2_grpc as metrics_v1_dashboard_admin_service_pb2_grpc


@dataclass(frozen=True)
class SettleDashboardNumberRecord:
    """What settle_dashboard_number keeps of each TransferDashboard response."""

    number: str
    reference_id: str


class SettleDashboardNumberWriter(Protocol):
    """Where settle_dashboard_number hands each record."""

    async def forward(self, record: SettleDashboardNumberRecord) -> None: ...


class SettleDashboardNumberDemandForecast:
    """Hands records to acme.forecasting.v1.DemandForecastService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_service_pb2_grpc.DemandForecastServiceStub(channel)

    async def forward(self, record: SettleDashboardNumberRecord) -> None:
        await self.stub.UpdateDemandForecast(
            forecasting_v1_demand_forecast_service_pb2.UpdateDemandForecastRequest(
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(demand_forecast_id=record.number),
            ),
            timeout=5,
        )


class SettleDashboardNumberDataShareQuery:
    """Sends records to acme.datahub.v1.DataShareQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_query_service_pb2_grpc.DataShareQueryServiceStub(channel)

    async def forward(self, record: SettleDashboardNumberRecord) -> None:
        await self.stub.PeekDataShare(
            datahub_v1_data_share_query_service_pb2.PeekDataShareRequest(
                data_share_id=record.reference_id,
            ),
            timeout=5,
        )


class SettleDashboardNumberNotebookIntegration:
    """Passes records to acme.datahub.v1.NotebookIntegrationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_integration_service_pb2_grpc.NotebookIntegrationServiceStub(channel)

    async def forward(self, record: SettleDashboardNumberRecord) -> None:
        await self.stub.AcknowledgeNotebookEvent(
            datahub_v1_notebook_integration_service_pb2.AcknowledgeNotebookEventRequest(
                notebook_id=record.reference_id,
            ),
            timeout=5,
        )


async def settle_dashboard_number(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.DashboardAdminService/TransferDashboard and hands what it keeps to the sink of its kind."""
    upstream = metrics_v1_dashboard_admin_service_pb2_grpc.DashboardAdminServiceStub(channel)
    got = await upstream.TransferDashboard(
        metrics_v1_dashboard_admin_service_pb2.TransferDashboardRequest(reason="current-settle-dashboard-number"),
        timeout=5,
    )
    row = SettleDashboardNumberRecord(
        number=got.dashboard.number,
        reference_id=got.outcome.reference_id,
    )
    sinks: list[SettleDashboardNumberWriter] = [
        SettleDashboardNumberDemandForecast(channel),
        SettleDashboardNumberDataShareQuery(channel),
        SettleDashboardNumberNotebookIntegration(channel),
    ]
    await sinks[2].forward(row)
