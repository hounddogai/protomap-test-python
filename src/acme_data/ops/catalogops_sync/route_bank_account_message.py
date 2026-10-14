"""Route bank account message: reads acme.banking.v1.BankAccountQueryService/PeekBankAccount and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.banking.v1 import bank_account_query_service_pb2 as banking_v1_bank_account_query_service_pb2
from acme.banking.v1 import bank_account_query_service_pb2_grpc as banking_v1_bank_account_query_service_pb2_grpc
from acme.deliveries.v1 import delivery_query_service_pb2 as deliveries_v1_delivery_query_service_pb2
from acme.deliveries.v1 import delivery_query_service_pb2_grpc as deliveries_v1_delivery_query_service_pb2_grpc
from acme.telehealth.v1 import telehealth_pb2 as telehealth_v1_telehealth_pb2
from acme.telehealth.v1 import video_visit_service_pb2 as telehealth_v1_video_visit_service_pb2
from acme.telehealth.v1 import video_visit_service_pb2_grpc as telehealth_v1_video_visit_service_pb2_grpc


@dataclass(frozen=True)
class RouteBankAccountMessageRecord:
    """What route_bank_account_message keeps of each PeekBankAccount response."""

    message: str
    status: str


class RouteBankAccountMessageTarget(Protocol):
    """Where route_bank_account_message hands each record."""

    async def deliver(self, record: RouteBankAccountMessageRecord) -> None: ...


class RouteBankAccountMessageAdmissionQuery:
    """Passes records to acme.admissions.v1.AdmissionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)

    async def deliver(self, record: RouteBankAccountMessageRecord) -> None:
        await self.stub.PeekAdmission(
            admissions_v1_admission_query_service_pb2.PeekAdmissionRequest(
                admission_id=record.status,
            ),
            timeout=30,
        )


class RouteBankAccountMessageDeliveryQuery:
    """Writes records to acme.deliveries.v1.DeliveryQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = deliveries_v1_delivery_query_service_pb2_grpc.DeliveryQueryServiceStub(channel)

    async def deliver(self, record: RouteBankAccountMessageRecord) -> None:
        await self.stub.CountDeliveries(
            deliveries_v1_delivery_query_service_pb2.CountDeliveriesRequest(
                filter=deliveries_v1_delivery_query_service_pb2.CountDeliveriesRequest.Filter(query=record.message),
            ),
            timeout=30,
        )


class RouteBankAccountMessageVideoVisit:
    """Passes records to acme.telehealth.v1.VideoVisitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_service_pb2_grpc.VideoVisitServiceStub(channel)

    async def deliver(self, record: RouteBankAccountMessageRecord) -> None:
        await self.stub.CreateVideoVisit(
            telehealth_v1_video_visit_service_pb2.CreateVideoVisitRequest(
                video_visit=telehealth_v1_telehealth_pb2.VideoVisit(video_visit_id=record.message),
                request_id=record.status,
            ),
            timeout=30,
        )


async def route_bank_account_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.banking.v1.BankAccountQueryService/PeekBankAccount and hands what it keeps to the sink of its kind."""
    source = banking_v1_bank_account_query_service_pb2_grpc.BankAccountQueryServiceStub(channel)
    got = await source.PeekBankAccount(
        banking_v1_bank_account_query_service_pb2.PeekBankAccountRequest(bank_account_id="primary-route-bank-account-message"),
        timeout=30,
    )
    row = RouteBankAccountMessageRecord(
        message=got.result.message,
        status=got.result.status,
    )
    sinks: list[RouteBankAccountMessageTarget] = [
        RouteBankAccountMessageAdmissionQuery(channel),
        RouteBankAccountMessageDeliveryQuery(channel),
        RouteBankAccountMessageVideoVisit(channel),
    ]
    await sinks[2].deliver(row)
