"""Settle admission options id: reads acme.admissions.v1.AdmissionCalculationService/CompareAdmissionOptions and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_calculation_service_pb2 as admissions_v1_admission_calculation_service_pb2
from acme.admissions.v1 import (
    admission_calculation_service_pb2_grpc as admissions_v1_admission_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import entity_calculation_service_pb2 as featurestore_v1_entity_calculation_service_pb2
from acme.featurestore.v1 import (
    entity_calculation_service_pb2_grpc as featurestore_v1_entity_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.ledger.v1 import ledger_account_validation_service_pb2 as ledger_v1_ledger_account_validation_service_pb2
from acme.ledger.v1 import (
    ledger_account_validation_service_pb2_grpc as ledger_v1_ledger_account_validation_service_pb2_grpc,
)
from acme.ledger.v1 import ledger_pb2 as ledger_v1_ledger_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SettleAdmissionOptionsIdRecord:
    """What settle_admission_options_id keeps of each CompareAdmissionOptions response."""

    admission_id: str
    message: str
    status: str


class SettleAdmissionOptionsIdWriter(Protocol):
    """Where settle_admission_options_id hands each record."""

    async def apply(self, record: SettleAdmissionOptionsIdRecord) -> None: ...


class SettleAdmissionOptionsIdLedgerAccountValidation:
    """Passes records to acme.ledger.v1.LedgerAccountValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ledger_v1_ledger_account_validation_service_pb2_grpc.LedgerAccountValidationServiceStub(channel)

    async def apply(self, record: SettleAdmissionOptionsIdRecord) -> None:
        await self.stub.NormalizeLedgerAccount(
            ledger_v1_ledger_account_validation_service_pb2.NormalizeLedgerAccountRequest(
                ledger_account=ledger_v1_ledger_pb2.LedgerAccount(ledger_account_id=record.status),
                ledger_account_id=record.message,
            ),
            timeout=15,
        )


class SettleAdmissionOptionsIdEntityCalculation:
    """Hands records to acme.featurestore.v1.EntityCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_calculation_service_pb2_grpc.EntityCalculationServiceStub(channel)

    async def apply(self, record: SettleAdmissionOptionsIdRecord) -> None:
        await self.stub.CompareEntityOptions(
            featurestore_v1_entity_calculation_service_pb2.CompareEntityOptionsRequest(
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.message),
            ),
            timeout=15,
        )


async def settle_admission_options_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.admissions.v1.AdmissionCalculationService/CompareAdmissionOptions and hands what it keeps to the
    sink of its kind.
    """
    source = admissions_v1_admission_calculation_service_pb2_grpc.AdmissionCalculationServiceStub(channel)
    response = await source.CompareAdmissionOptions(
        admissions_v1_admission_calculation_service_pb2.CompareAdmissionOptionsRequest(admission_id="primary-settle-admission-options-id"),
        timeout=15,
    )
    item = SettleAdmissionOptionsIdRecord(
        admission_id=response.admission.admission_id,
        message=normalize(response.result.message),
        status=response.result.status,
    )
    for sink in (
        SettleAdmissionOptionsIdLedgerAccountValidation(channel),
        SettleAdmissionOptionsIdEntityCalculation(channel),
    ):
        await sink.apply(item)
