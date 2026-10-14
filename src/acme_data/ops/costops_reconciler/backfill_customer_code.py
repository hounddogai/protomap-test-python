"""Backfill customer code: reads acme.customers.v1.CustomerCalculationService/SimulateCustomer and hands what it
keeps to acme.analytics.v1.FunnelApprovalService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.analytics.v1 import funnel_approval_service_pb2 as analytics_v1_funnel_approval_service_pb2
from acme.analytics.v1 import funnel_approval_service_pb2_grpc as analytics_v1_funnel_approval_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import customer_calculation_service_pb2 as customers_v1_customer_calculation_service_pb2
from acme.customers.v1 import (
    customer_calculation_service_pb2_grpc as customers_v1_customer_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class BackfillCustomerCodeRecord:
    """What backfill_customer_code keeps of each SimulateCustomer response."""

    currency_code: str
    message: str
    customer_id: str
    correlation_id: str


class BackfillCustomerCodeFunnelApproval:
    """Hands records to acme.analytics.v1.FunnelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_approval_service_pb2_grpc.FunnelApprovalServiceStub(channel)

    async def apply(self, record: BackfillCustomerCodeRecord) -> None:
        await self.stub.ListPendingFunnels(
            analytics_v1_funnel_approval_service_pb2.ListPendingFunnelsRequest(
                filter=analytics_v1_funnel_approval_service_pb2.ListPendingFunnelsRequest.Filter(
                    region=record.currency_code,
                    owner_id=record.message,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
            ),
            timeout=10,
        )


async def backfill_customer_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerCalculationService/SimulateCustomer and hands what it keeps to
    acme.analytics.v1.FunnelApprovalService.
    """
    origin = customers_v1_customer_calculation_service_pb2_grpc.CustomerCalculationServiceStub(channel)
    got = await origin.SimulateCustomer(
        customers_v1_customer_calculation_service_pb2.SimulateCustomerRequest(customer_id="live-backfill-customer-code"),
        timeout=10,
    )
    record = BackfillCustomerCodeRecord(
        currency_code=normalize(got.breakdown.currency_code),
        message=got.result.message,
        customer_id=got.customer.customer_id,
        correlation_id=got.result.correlation_id,
    )
    await BackfillCustomerCodeFunnelApproval(channel).apply(record)
