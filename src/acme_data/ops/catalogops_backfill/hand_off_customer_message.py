"""Hand off customer message: reads acme.customers.v1.CustomerService/UpdateCustomer and hands what it keeps to
acme.messaging.v1.ConversationQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import customer_service_pb2 as customers_v1_customer_service_pb2
from acme.customers.v1 import customer_service_pb2_grpc as customers_v1_customer_service_pb2_grpc
from acme.messaging.v1 import conversation_query_service_pb2 as messaging_v1_conversation_query_service_pb2
from acme.messaging.v1 import conversation_query_service_pb2_grpc as messaging_v1_conversation_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class HandOffCustomerMessageRecord:
    """What hand_off_customer_message keeps of each UpdateCustomer response."""

    message: str
    customer_id: str
    correlation_id: str
    status: str


class HandOffCustomerMessageConversationQuery:
    """Passes records to acme.messaging.v1.ConversationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = messaging_v1_conversation_query_service_pb2_grpc.ConversationQueryServiceStub(channel)

    async def deliver(self, record: HandOffCustomerMessageRecord) -> None:
        await self.stub.BrowseConversations(
            messaging_v1_conversation_query_service_pb2.BrowseConversationsRequest(
                filter=messaging_v1_conversation_query_service_pb2.BrowseConversationsRequest.Filter(
                    query=record.correlation_id,
                ),
                order_by=record.status,
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=30,
        )


async def hand_off_customer_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerService/UpdateCustomer and hands what it keeps to
    acme.messaging.v1.ConversationQueryService.
    """
    upstream = customers_v1_customer_service_pb2_grpc.CustomerServiceStub(channel)
    response = await upstream.UpdateCustomer(customers_v1_customer_service_pb2.UpdateCustomerRequest(), timeout=30)
    record = HandOffCustomerMessageRecord(
        message=response.result.message,
        customer_id=response.customer.customer_id,
        correlation_id=response.result.correlation_id,
        status=normalize(response.result.status),
    )
    await HandOffCustomerMessageConversationQuery(channel).deliver(record)
