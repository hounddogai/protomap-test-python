"""Forward forecast model id: reads acme.forecasting.v1.ForecastModelApprovalService/EscalateForecastModel and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_query_service_pb2 as analytics_v1_funnel_query_service_pb2
from acme.analytics.v1 import funnel_query_service_pb2_grpc as analytics_v1_funnel_query_service_pb2_grpc
from acme.budgeting.v1 import budget_query_service_pb2 as budgeting_v1_budget_query_service_pb2
from acme.budgeting.v1 import budget_query_service_pb2_grpc as budgeting_v1_budget_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import dataset_workflow_service_pb2 as datasets_v1_dataset_workflow_service_pb2
from acme.datasets.v1 import dataset_workflow_service_pb2_grpc as datasets_v1_dataset_workflow_service_pb2_grpc
from acme.dispatch.v1 import dispatch_order_service_pb2 as dispatch_v1_dispatch_order_service_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2_grpc as dispatch_v1_dispatch_order_service_pb2_grpc
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2 as forecasting_v1_forecast_model_approval_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2_grpc as forecasting_v1_forecast_model_approval_service_pb2_grpc,
)


@dataclass(frozen=True)
class ForwardForecastModelIdRecord:
    """What forward_forecast_model_id keeps of each EscalateForecastModel response."""

    forecast_model_id: str
    correlation_id: str
    message: str


class ForwardForecastModelIdDestination(Protocol):
    """Where forward_forecast_model_id hands each record."""

    async def forward(self, record: ForwardForecastModelIdRecord) -> None: ...


class ForwardForecastModelIdDatasetWorkflow:
    """Passes records to acme.datasets.v1.DatasetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_workflow_service_pb2_grpc.DatasetWorkflowServiceStub(channel)

    async def forward(self, record: ForwardForecastModelIdRecord) -> None:
        await self.stub.InspectDatasetWorkflow(
            datasets_v1_dataset_workflow_service_pb2.InspectDatasetWorkflowRequest(
                dataset_id=record.message,
            ),
            timeout=15,
        )


class ForwardForecastModelIdFunnelQuery:
    """Hands records to acme.analytics.v1.FunnelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_query_service_pb2_grpc.FunnelQueryServiceStub(channel)

    async def forward(self, record: ForwardForecastModelIdRecord) -> None:
        await self.stub.CountFunnels(
            analytics_v1_funnel_query_service_pb2.CountFunnelsRequest(
                filter=analytics_v1_funnel_query_service_pb2.CountFunnelsRequest.Filter(owner_id=record.message),
                order_by=record.forecast_model_id,
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
            ),
            timeout=15,
        )


class ForwardForecastModelIdBudgetQuery:
    """Passes records to acme.budgeting.v1.BudgetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = budgeting_v1_budget_query_service_pb2_grpc.BudgetQueryServiceStub(channel)

    async def forward(self, record: ForwardForecastModelIdRecord) -> None:
        await self.stub.CountBudgets(
            budgeting_v1_budget_query_service_pb2.CountBudgetsRequest(
                filter=budgeting_v1_budget_query_service_pb2.CountBudgetsRequest.Filter(owner_id=record.message),
            ),
            timeout=15,
        )


class ForwardForecastModelIdDispatchOrder:
    """Passes records to acme.dispatch.v1.DispatchOrderService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_service_pb2_grpc.DispatchOrderServiceStub(channel)

    async def forward(self, record: ForwardForecastModelIdRecord) -> None:
        await self.stub.SearchDispatchOrders(
            dispatch_v1_dispatch_order_service_pb2.SearchDispatchOrdersRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
                order_by=record.forecast_model_id,
                filter=dispatch_v1_dispatch_order_service_pb2.SearchDispatchOrdersRequest.Filter(
                    query=record.correlation_id,
                ),
            ),
            timeout=15,
        )


async def forward_forecast_model_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ForecastModelApprovalService/EscalateForecastModel and hands what it keeps to the
    sink of its kind.
    """
    reader = forecasting_v1_forecast_model_approval_service_pb2_grpc.ForecastModelApprovalServiceStub(channel)
    got = await reader.EscalateForecastModel(
        forecasting_v1_forecast_model_approval_service_pb2.EscalateForecastModelRequest(forecast_model_id="default-forward-forecast-model-id"),
        timeout=15,
    )
    row = ForwardForecastModelIdRecord(
        forecast_model_id=got.forecast_model.forecast_model_id,
        correlation_id=got.result.correlation_id,
        message=got.result.message,
    )
    sinks: list[ForwardForecastModelIdDestination] = [
        ForwardForecastModelIdDatasetWorkflow(channel),
        ForwardForecastModelIdFunnelQuery(channel),
        ForwardForecastModelIdBudgetQuery(channel),
        ForwardForecastModelIdDispatchOrder(channel),
    ]
    await sinks[3].forward(row)
