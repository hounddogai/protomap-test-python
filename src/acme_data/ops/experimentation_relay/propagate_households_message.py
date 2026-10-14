"""Propagate households message: reads acme.customers.v1.HouseholdQueryService/SuggestHouseholds and hands what it
keeps to acme.customers.v1.CustomerService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.customers.v1 import customer_service_pb2 as customers_v1_customer_service_pb2
from acme.customers.v1 import customer_service_pb2_grpc as customers_v1_customer_service_pb2_grpc
from acme.customers.v1 import household_query_service_pb2 as customers_v1_household_query_service_pb2
from acme.customers.v1 import household_query_service_pb2_grpc as customers_v1_household_query_service_pb2_grpc


@dataclass(frozen=True)
class PropagateHouseholdsMessageRecord:
    """What propagate_households_message keeps of each SuggestHouseholds response."""

    message: str
    next_page_token: str


class PropagateHouseholdsMessageCustomer:
    """Writes records to acme.customers.v1.CustomerService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_service_pb2_grpc.CustomerServiceStub(channel)

    async def deliver(self, record: PropagateHouseholdsMessageRecord) -> None:
        await self.stub.GetCustomer(
            customers_v1_customer_service_pb2.GetCustomerRequest(
                customer_id=record.next_page_token,
            ),
            timeout=30,
        )


async def propagate_households_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.HouseholdQueryService/SuggestHouseholds and hands what it keeps to
    acme.customers.v1.CustomerService.
    """
    reader = customers_v1_household_query_service_pb2_grpc.HouseholdQueryServiceStub(channel)
    response = await reader.SuggestHouseholds(
        customers_v1_household_query_service_pb2.SuggestHouseholdsRequest(order_by="nightly-propagate-households-message"),
        timeout=30,
    )
    item = PropagateHouseholdsMessageRecord(
        message=response.result.message,
        next_page_token=response.page_info.next_page_token,
    )
    await PropagateHouseholdsMessageCustomer(channel).deliver(item)
