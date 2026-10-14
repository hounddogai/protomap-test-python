"""Carry crypto key id: reads acme.keymanagement.v1.CryptoKeyService/GetCryptoKey and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_approval_service_pb2 as customers_v1_consent_record_approval_service_pb2
from acme.customers.v1 import (
    consent_record_approval_service_pb2_grpc as customers_v1_consent_record_approval_service_pb2_grpc,
)
from acme.customers.v1 import consent_record_workflow_service_pb2 as customers_v1_consent_record_workflow_service_pb2
from acme.customers.v1 import (
    consent_record_workflow_service_pb2_grpc as customers_v1_consent_record_workflow_service_pb2_grpc,
)
from acme.keymanagement.v1 import crypto_key_service_pb2 as keymanagement_v1_crypto_key_service_pb2
from acme.keymanagement.v1 import crypto_key_service_pb2_grpc as keymanagement_v1_crypto_key_service_pb2_grpc
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2 as recommendations_v1_interaction_lifecycle_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2_grpc as recommendations_v1_interaction_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryCryptoKeyIdRecord:
    """What carry_crypto_key_id keeps of each GetCryptoKey response."""

    correlation_id: str
    status: str
    message: str
    crypto_key_id: str


class CarryCryptoKeyIdSink(Protocol):
    """Where carry_crypto_key_id hands each record."""

    async def apply(self, record: CarryCryptoKeyIdRecord) -> None: ...


class CarryCryptoKeyIdConsentRecordApproval:
    """Passes records to acme.customers.v1.ConsentRecordApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_approval_service_pb2_grpc.ConsentRecordApprovalServiceStub(channel)

    @retry_transient
    async def apply(self, record: CarryCryptoKeyIdRecord) -> None:
        await self.stub.RecallConsentRecord(
            customers_v1_consent_record_approval_service_pb2.RecallConsentRecordRequest(
                reason=record.status,
                consent_record_id=record.correlation_id,
            ),
            timeout=15,
        )


class CarryCryptoKeyIdConsentRecordWorkflow:
    """Hands records to acme.customers.v1.ConsentRecordWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_workflow_service_pb2_grpc.ConsentRecordWorkflowServiceStub(channel)

    @retry_transient
    async def apply(self, record: CarryCryptoKeyIdRecord) -> None:
        await self.stub.ListConsentRecordWorkflows(
            customers_v1_consent_record_workflow_service_pb2.ListConsentRecordWorkflowsRequest(
                filter=customers_v1_consent_record_workflow_service_pb2.ListConsentRecordWorkflowsRequest.Filter(
                    owner_id=record.crypto_key_id,
                ),
                order_by=record.message,
            ),
            timeout=15,
        )


class CarryCryptoKeyIdInteractionLifecycle:
    """Hands records to acme.recommendations.v1.InteractionLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_lifecycle_service_pb2_grpc.InteractionLifecycleServiceStub(channel)

    async def apply(self, record: CarryCryptoKeyIdRecord) -> None:
        await self.stub.TerminateInteraction(
            recommendations_v1_interaction_lifecycle_service_pb2.TerminateInteractionRequest(
                reason=record.status,
                details=recommendations_v1_interaction_lifecycle_service_pb2.TerminateInteractionRequest.Details(
                    reason_code=record.crypto_key_id,
                ),
            ),
            timeout=15,
        )


class CarryCryptoKeyIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: CarryCryptoKeyIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def carry_crypto_key_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.keymanagement.v1.CryptoKeyService/GetCryptoKey and hands what it keeps to the sink of its kind."""
    origin = keymanagement_v1_crypto_key_service_pb2_grpc.CryptoKeyServiceStub(channel)
    found = await origin.GetCryptoKey(
        keymanagement_v1_crypto_key_service_pb2.GetCryptoKeyRequest(crypto_key_id="main-carry-crypto-key-id"),
        timeout=15,
    )
    record = CarryCryptoKeyIdRecord(
        correlation_id=found.result.correlation_id,
        status=found.result.status,
        message=normalize(found.result.message),
        crypto_key_id=normalize(found.crypto_key.crypto_key_id),
    )
    await deliver_carry_crypto_key_id(channel, "consent-record-approval", record)


async def deliver_carry_crypto_key_id(channel: grpc.aio.Channel, kind: str, record: CarryCryptoKeyIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: CarryCryptoKeyIdSink
    match kind:
        case "consent-record-approval":
            sink = CarryCryptoKeyIdConsentRecordApproval(channel)
        case "consent-record-workflow":
            sink = CarryCryptoKeyIdConsentRecordWorkflow(channel)
        case "interaction-lifecycle":
            sink = CarryCryptoKeyIdInteractionLifecycle(channel)
        case _:
            sink = CarryCryptoKeyIdLogOnly()
    await sink.apply(record)
