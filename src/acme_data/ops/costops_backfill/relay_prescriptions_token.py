"""Relay prescriptions token: reads acme.prescriptions.v1.PrescriptionService/ListPrescriptions and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.messaging.v1 import conversation_calculation_service_pb2 as messaging_v1_conversation_calculation_service_pb2
from acme.messaging.v1 import (
    conversation_calculation_service_pb2_grpc as messaging_v1_conversation_calculation_service_pb2_grpc,
)
from acme.messaging.v1 import messaging_pb2 as messaging_v1_messaging_pb2
from acme.prescriptions.v1 import prescription_service_pb2 as prescriptions_v1_prescription_service_pb2
from acme.prescriptions.v1 import prescription_service_pb2_grpc as prescriptions_v1_prescription_service_pb2_grpc
from acme.prescriptions.v1 import prescriptions_pb2 as prescriptions_v1_prescriptions_pb2
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2 as ratelimiting_v1_rate_limit_calculation_service_pb2,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2_grpc as ratelimiting_v1_rate_limit_calculation_service_pb2_grpc,
)
from acme.ratelimiting.v1 import ratelimiting_pb2 as ratelimiting_v1_ratelimiting_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayPrescriptionsTokenRecord:
    """What relay_prescriptions_token keeps of each ListPrescriptions response."""

    next_page_token: str
    message: str
    status: str
    correlation_id: str


class RelayPrescriptionsTokenSink(Protocol):
    """Where relay_prescriptions_token hands each record."""

    async def send(self, record: RelayPrescriptionsTokenRecord) -> None: ...


class RelayPrescriptionsTokenPrescription:
    """Writes records to acme.prescriptions.v1.PrescriptionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_service_pb2_grpc.PrescriptionServiceStub(channel)

    async def send(self, record: RelayPrescriptionsTokenRecord) -> None:
        await self.stub.UpdatePrescription(
            prescriptions_v1_prescription_service_pb2.UpdatePrescriptionRequest(
                prescription=prescriptions_v1_prescriptions_pb2.Prescription(
                    notes=record.message,
                    prescription_id=record.status,
                    number=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class RelayPrescriptionsTokenRateLimitCalculation:
    """Hands records to acme.ratelimiting.v1.RateLimitCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_calculation_service_pb2_grpc.RateLimitCalculationServiceStub(channel)

    async def send(self, record: RelayPrescriptionsTokenRecord) -> None:
        await self.stub.CompareRateLimitOptions(
            ratelimiting_v1_rate_limit_calculation_service_pb2.CompareRateLimitOptionsRequest(
                details=ratelimiting_v1_rate_limit_calculation_service_pb2.CompareRateLimitOptionsRequest.Details(
                    currency_code=record.next_page_token,
                ),
                rate_limit=ratelimiting_v1_ratelimiting_pb2.RateLimit(
                    rate_limit_id=record.correlation_id,
                    name=record.message,
                ),
            ),
            timeout=15,
        )


class RelayPrescriptionsTokenConversationCalculation:
    """Hands records to acme.messaging.v1.ConversationCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = messaging_v1_conversation_calculation_service_pb2_grpc.ConversationCalculationServiceStub(channel)

    async def send(self, record: RelayPrescriptionsTokenRecord) -> None:
        await self.stub.RecalculateConversations(
            messaging_v1_conversation_calculation_service_pb2.RecalculateConversationsRequest(
                reason=record.status,
                conversation=messaging_v1_messaging_pb2.Conversation(
                    conversation_id=record.message,
                    subject=record.next_page_token,
                ),
            ),
            timeout=15,
        )


async def relay_prescriptions_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.prescriptions.v1.PrescriptionService/ListPrescriptions and hands what it keeps to the sink of its
    kind.
    """
    origin = prescriptions_v1_prescription_service_pb2_grpc.PrescriptionServiceStub(channel)
    got = await origin.ListPrescriptions(
        prescriptions_v1_prescription_service_pb2.ListPrescriptionsRequest(order_by="default-relay-prescriptions-token"),
        timeout=15,
    )
    item = RelayPrescriptionsTokenRecord(
        next_page_token=got.page_info.next_page_token,
        message=normalize(got.result.message),
        status=normalize(got.result.status),
        correlation_id=got.result.correlation_id,
    )
    sinks: dict[str, RelayPrescriptionsTokenSink] = {
        "prescription": RelayPrescriptionsTokenPrescription(channel),
        "rate-limit-calculation": RelayPrescriptionsTokenRateLimitCalculation(channel),
        "conversation-calculation": RelayPrescriptionsTokenConversationCalculation(channel),
    }
    await route_relay_prescriptions_token(item, "rate-limit-calculation", sinks)


async def route_relay_prescriptions_token(
    record: RelayPrescriptionsTokenRecord,
    kind: str,
    sinks: dict[str,
    RelayPrescriptionsTokenSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
