"""Relay contract status: reads acme.contracts.v1.ContractService/GetContract and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.billing.v1 import billing_account_query_service_pb2 as billing_v1_billing_account_query_service_pb2
from acme.billing.v1 import billing_account_query_service_pb2_grpc as billing_v1_billing_account_query_service_pb2_grpc
from acme.contracts.v1 import contract_service_pb2 as contracts_v1_contract_service_pb2
from acme.contracts.v1 import contract_service_pb2_grpc as contracts_v1_contract_service_pb2_grpc
from acme.secrets.v1 import secret_query_service_pb2 as secrets_v1_secret_query_service_pb2
from acme.secrets.v1 import secret_query_service_pb2_grpc as secrets_v1_secret_query_service_pb2_grpc
from acme.shipping.v1 import shipment_query_service_pb2 as shipping_v1_shipment_query_service_pb2
from acme.shipping.v1 import shipment_query_service_pb2_grpc as shipping_v1_shipment_query_service_pb2_grpc
from acme.tours.v1 import tour_service_pb2 as tours_v1_tour_service_pb2
from acme.tours.v1 import tour_service_pb2_grpc as tours_v1_tour_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayContractStatusRecord:
    """What relay_contract_status keeps of each GetContract response."""

    status: str
    message: str
    correlation_id: str
    number: str


class RelayContractStatusSink(Protocol):
    """Where relay_contract_status hands each record."""

    async def send(self, record: RelayContractStatusRecord) -> None: ...


class RelayContractStatusShipmentQuery:
    """Passes records to acme.shipping.v1.ShipmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shipping_v1_shipment_query_service_pb2_grpc.ShipmentQueryServiceStub(channel)

    async def send(self, record: RelayContractStatusRecord) -> None:
        await self.stub.PeekShipment(
            shipping_v1_shipment_query_service_pb2.PeekShipmentRequest(
                shipment_id=record.message,
            ),
            timeout=30,
        )


class RelayContractStatusTour:
    """Sends records to acme.tours.v1.TourService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = tours_v1_tour_service_pb2_grpc.TourServiceStub(channel)

    async def send(self, record: RelayContractStatusRecord) -> None:
        await self.stub.DeleteTour(tours_v1_tour_service_pb2.DeleteTourRequest(etag=record.number), timeout=30)


class RelayContractStatusBillingAccountQuery:
    """Hands records to acme.billing.v1.BillingAccountQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = billing_v1_billing_account_query_service_pb2_grpc.BillingAccountQueryServiceStub(channel)

    async def send(self, record: RelayContractStatusRecord) -> None:
        await self.stub.FindBillingAccounts(
            billing_v1_billing_account_query_service_pb2.FindBillingAccountsRequest(
                filter=billing_v1_billing_account_query_service_pb2.FindBillingAccountsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=30,
        )


class RelayContractStatusSecretQuery:
    """Passes records to acme.secrets.v1.SecretQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = secrets_v1_secret_query_service_pb2_grpc.SecretQueryServiceStub(channel)

    async def send(self, record: RelayContractStatusRecord) -> None:
        await self.stub.FindSecrets(
            secrets_v1_secret_query_service_pb2.FindSecretsRequest(
                order_by=record.number,
                filter=secrets_v1_secret_query_service_pb2.FindSecretsRequest.Filter(
                    region=record.status,
                    query=record.correlation_id,
                ),
            ),
            timeout=30,
        )


async def relay_contract_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.contracts.v1.ContractService/GetContract and hands what it keeps to the sink of its kind."""
    origin = contracts_v1_contract_service_pb2_grpc.ContractServiceStub(channel)
    got = await origin.GetContract(
        contracts_v1_contract_service_pb2.GetContractRequest(contract_id="current-relay-contract-status"),
        timeout=30,
    )
    item = RelayContractStatusRecord(
        status=normalize(got.result.status),
        message=got.result.message,
        correlation_id=got.result.correlation_id,
        number=got.contract.number,
    )
    sinks: dict[str, RelayContractStatusSink] = {
        "shipment-query": RelayContractStatusShipmentQuery(channel),
        "tour": RelayContractStatusTour(channel),
        "billing-account-query": RelayContractStatusBillingAccountQuery(channel),
        "secret-query": RelayContractStatusSecretQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "secret-query":
            continue
        await sink.send(item)
