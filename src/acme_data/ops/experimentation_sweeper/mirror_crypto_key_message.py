"""Mirror crypto key message: reads acme.keymanagement.v1.CryptoKeyCalculationService/SimulateCryptoKey and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.configuration.v1 import config_set_query_service_pb2 as configuration_v1_config_set_query_service_pb2
from acme.configuration.v1 import (
    config_set_query_service_pb2_grpc as configuration_v1_config_set_query_service_pb2_grpc,
)
from acme.customers.v1 import preference_import_service_pb2 as customers_v1_preference_import_service_pb2
from acme.customers.v1 import preference_import_service_pb2_grpc as customers_v1_preference_import_service_pb2_grpc
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2 as keymanagement_v1_crypto_key_calculation_service_pb2,
)
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2_grpc as keymanagement_v1_crypto_key_calculation_service_pb2_grpc,
)
from acme.ticketing.v1 import ticket_query_service_pb2 as ticketing_v1_ticket_query_service_pb2
from acme.ticketing.v1 import ticket_query_service_pb2_grpc as ticketing_v1_ticket_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorCryptoKeyMessageRecord:
    """What mirror_crypto_key_message keeps of each SimulateCryptoKey response."""

    message: str
    correlation_id: str
    currency_code: str
    breakdown_currency_code: str


class MirrorCryptoKeyMessageDestination(Protocol):
    """Where mirror_crypto_key_message hands each record."""

    async def deliver(self, record: MirrorCryptoKeyMessageRecord) -> None: ...


class MirrorCryptoKeyMessagePreferenceImport:
    """Writes records to acme.customers.v1.PreferenceImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_import_service_pb2_grpc.PreferenceImportServiceStub(channel)

    async def deliver(self, record: MirrorCryptoKeyMessageRecord) -> None:
        await self.stub.CancelPreferenceImport(
            customers_v1_preference_import_service_pb2.CancelPreferenceImportRequest(
                preference_id=record.correlation_id,
                reason=record.message,
            ),
            timeout=10,
        )


class MirrorCryptoKeyMessageTicketQuery:
    """Writes records to acme.ticketing.v1.TicketQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ticketing_v1_ticket_query_service_pb2_grpc.TicketQueryServiceStub(channel)

    async def deliver(self, record: MirrorCryptoKeyMessageRecord) -> None:
        await self.stub.SummarizeTickets(
            ticketing_v1_ticket_query_service_pb2.SummarizeTicketsRequest(
                details=ticketing_v1_ticket_query_service_pb2.SummarizeTicketsRequest.Details(
                    cron=record.correlation_id,
                    format=record.currency_code,
                ),
            ),
            timeout=10,
        )


class MirrorCryptoKeyMessageConfigSetQuery:
    """Writes records to acme.configuration.v1.ConfigSetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_query_service_pb2_grpc.ConfigSetQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: MirrorCryptoKeyMessageRecord) -> None:
        await self.stub.CountConfigSets(
            configuration_v1_config_set_query_service_pb2.CountConfigSetsRequest(
                filter=configuration_v1_config_set_query_service_pb2.CountConfigSetsRequest.Filter(
                    owner_id=record.message,
                ),
            ),
            timeout=10,
        )


async def mirror_crypto_key_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.keymanagement.v1.CryptoKeyCalculationService/SimulateCryptoKey and hands what it keeps to the sink
    of its kind.
    """
    source = keymanagement_v1_crypto_key_calculation_service_pb2_grpc.CryptoKeyCalculationServiceStub(channel)
    found = await source.SimulateCryptoKey(
        keymanagement_v1_crypto_key_calculation_service_pb2.SimulateCryptoKeyRequest(crypto_key_id="main-mirror-crypto-key-message"),
        timeout=10,
    )
    item = MirrorCryptoKeyMessageRecord(
        message=found.result.message,
        correlation_id=found.result.correlation_id,
        currency_code=found.crypto_key.currency_code,
        breakdown_currency_code=found.breakdown.currency_code,
    )
    await act_on_mirror_crypto_key_message(channel, "preference-import", item)


async def act_on_mirror_crypto_key_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorCryptoKeyMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "preference-import": lambda: MirrorCryptoKeyMessagePreferenceImport(channel).deliver(record),
        "ticket-query": lambda: MirrorCryptoKeyMessageTicketQuery(channel).deliver(record),
        "config-set-query": lambda: MirrorCryptoKeyMessageConfigSetQuery(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
