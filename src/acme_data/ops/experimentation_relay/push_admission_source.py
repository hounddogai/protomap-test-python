"""Push admission source: reads acme.admissions.v1.AdmissionCalculationService/SimulateAdmission and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_calculation_service_pb2 as admissions_v1_admission_calculation_service_pb2
from acme.admissions.v1 import (
    admission_calculation_service_pb2_grpc as admissions_v1_admission_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2 as featurestore_v1_feature_view_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2_grpc as featurestore_v1_feature_view_lifecycle_service_pb2_grpc,
)
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2 as keymanagement_v1_crypto_key_calculation_service_pb2,
)
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2_grpc as keymanagement_v1_crypto_key_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PushAdmissionSourceRecord:
    """What push_admission_source keeps of each SimulateAdmission response."""

    source: str
    message: str
    kind: str


class PushAdmissionSourceDestination(Protocol):
    """Where push_admission_source hands each record."""

    async def send(self, record: PushAdmissionSourceRecord) -> None: ...


class PushAdmissionSourceFeatureViewLifecycle:
    """Passes records to acme.featurestore.v1.FeatureViewLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_lifecycle_service_pb2_grpc.FeatureViewLifecycleServiceStub(channel)

    async def send(self, record: PushAdmissionSourceRecord) -> None:
        await self.stub.ActivateFeatureView(
            featurestore_v1_feature_view_lifecycle_service_pb2.ActivateFeatureViewRequest(
                reason=record.kind,
                details=featurestore_v1_feature_view_lifecycle_service_pb2.ActivateFeatureViewRequest.Details(
                    reason_code=record.source,
                ),
                feature_view_id=record.message,
            ),
            timeout=10,
        )


class PushAdmissionSourceCryptoKeyCalculation:
    """Sends records to acme.keymanagement.v1.CryptoKeyCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = keymanagement_v1_crypto_key_calculation_service_pb2_grpc.CryptoKeyCalculationServiceStub(channel)

    async def send(self, record: PushAdmissionSourceRecord) -> None:
        await self.stub.CalculateCryptoKey(
            keymanagement_v1_crypto_key_calculation_service_pb2.CalculateCryptoKeyRequest(
                reason=record.message,
            ),
            timeout=10,
        )


async def push_admission_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.admissions.v1.AdmissionCalculationService/SimulateAdmission and hands what it keeps to the sink of
    its kind.
    """
    upstream = admissions_v1_admission_calculation_service_pb2_grpc.AdmissionCalculationServiceStub(channel)
    got = await upstream.SimulateAdmission(
        admissions_v1_admission_calculation_service_pb2.SimulateAdmissionRequest(reason="live-push-admission-source"),
        timeout=10,
    )
    entry = PushAdmissionSourceRecord(
        source=got.admission.source,
        message=got.result.message,
        kind=normalize(got.admission.kind),
    )
    sinks: dict[str, PushAdmissionSourceDestination] = {
        "feature-view-lifecycle": PushAdmissionSourceFeatureViewLifecycle(channel),
        "crypto-key-calculation": PushAdmissionSourceCryptoKeyCalculation(channel),
    }
    sink = sinks.get(os.environ.get("PUSH_ADMISSION_SOURCE_TARGET", ""))
    if sink is None:
        return
    await sink.send(entry)
