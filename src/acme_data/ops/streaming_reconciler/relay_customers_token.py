"""Relay customers token: reads acme.customers.v1.CustomerService/ListCustomers and hands what it keeps to
acme.documents.v1.DocumentQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.customers.v1 import customer_service_pb2 as customers_v1_customer_service_pb2
from acme.customers.v1 import customer_service_pb2_grpc as customers_v1_customer_service_pb2_grpc
from acme.documents.v1 import document_query_service_pb2 as documents_v1_document_query_service_pb2
from acme.documents.v1 import document_query_service_pb2_grpc as documents_v1_document_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayCustomersTokenRecord:
    """What relay_customers_token keeps of each ListCustomers response."""

    next_page_token: str
    message: str
    correlation_id: str


class RelayCustomersTokenDocumentQuery:
    """Hands records to acme.documents.v1.DocumentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_query_service_pb2_grpc.DocumentQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RelayCustomersTokenRecord) -> None:
        await self.stub.CountDocuments(
            documents_v1_document_query_service_pb2.CountDocumentsRequest(
                filter=documents_v1_document_query_service_pb2.CountDocumentsRequest.Filter(
                    region=record.message,
                    owner_id=record.correlation_id,
                    query=record.next_page_token,
                ),
            ),
            timeout=10,
        )


async def relay_customers_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerService/ListCustomers and hands what it keeps to
    acme.documents.v1.DocumentQueryService.
    """
    upstream = customers_v1_customer_service_pb2_grpc.CustomerServiceStub(channel)
    response = await upstream.ListCustomers(
        customers_v1_customer_service_pb2.ListCustomersRequest(order_by="main-relay-customers-token"),
        timeout=10,
    )
    row = RelayCustomersTokenRecord(
        next_page_token=normalize(response.page_info.next_page_token),
        message=response.result.message,
        correlation_id=response.result.correlation_id,
    )
    await RelayCustomersTokenDocumentQuery(channel).deliver(row)
