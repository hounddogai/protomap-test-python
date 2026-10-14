"""Forward crypto key id: reads acme.keymanagement.v1.CryptoKeyCalculationService/EstimateCryptoKey and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import (
    anomaly_feedback_approval_service_pb2 as anomalies_v1_anomaly_feedback_approval_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_approval_service_pb2_grpc as anomalies_v1_anomaly_feedback_approval_service_pb2_grpc,
)
from acme.anomalies.v1 import detector_validation_service_pb2 as anomalies_v1_detector_validation_service_pb2
from acme.anomalies.v1 import detector_validation_service_pb2_grpc as anomalies_v1_detector_validation_service_pb2_grpc
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2 as keymanagement_v1_crypto_key_calculation_service_pb2,
)
from acme.keymanagement.v1 import (
    crypto_key_calculation_service_pb2_grpc as keymanagement_v1_crypto_key_calculation_service_pb2_grpc,
)


@dataclass(frozen=True)
class ForwardCryptoKeyIdRecord:
    """What forward_crypto_key_id keeps of each EstimateCryptoKey response."""

    crypto_key_id: str
    currency_code: str
    crypto_key_currency_code: str


class ForwardCryptoKeyIdWriter(Protocol):
    """Where forward_crypto_key_id hands each record."""

    async def write(self, record: ForwardCryptoKeyIdRecord) -> None: ...


class ForwardCryptoKeyIdDetectorValidation:
    """Passes records to acme.anomalies.v1.DetectorValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_validation_service_pb2_grpc.DetectorValidationServiceStub(channel)

    async def write(self, record: ForwardCryptoKeyIdRecord) -> None:
        await self.stub.PreviewDetector(
            anomalies_v1_detector_validation_service_pb2.PreviewDetectorRequest(
                detector_id=record.crypto_key_id,
                detector=anomalies_v1_anomalies_pb2.Detector(detector_id=record.currency_code),
            ),
            timeout=5,
        )


class ForwardCryptoKeyIdAnomalyFeedbackApproval:
    """Writes records to acme.anomalies.v1.AnomalyFeedbackApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_approval_service_pb2_grpc.AnomalyFeedbackApprovalServiceStub(channel)

    async def write(self, record: ForwardCryptoKeyIdRecord) -> None:
        await self.stub.ApproveAnomalyFeedback(
            anomalies_v1_anomaly_feedback_approval_service_pb2.ApproveAnomalyFeedbackRequest(
                anomaly_feedback=anomalies_v1_anomalies_pb2.AnomalyFeedback(correlation_id=record.crypto_key_id),
            ),
            timeout=5,
        )


async def forward_crypto_key_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.keymanagement.v1.CryptoKeyCalculationService/EstimateCryptoKey and hands what it keeps to the sink
    of its kind.
    """
    upstream = keymanagement_v1_crypto_key_calculation_service_pb2_grpc.CryptoKeyCalculationServiceStub(channel)
    got = await upstream.EstimateCryptoKey(
        keymanagement_v1_crypto_key_calculation_service_pb2.EstimateCryptoKeyRequest(crypto_key_id="main-forward-crypto-key-id"),
        timeout=5,
    )
    record = ForwardCryptoKeyIdRecord(
        crypto_key_id=got.crypto_key.crypto_key_id,
        currency_code=got.breakdown.currency_code,
        crypto_key_currency_code=got.crypto_key.currency_code,
    )
    sinks: list[ForwardCryptoKeyIdWriter] = [
        ForwardCryptoKeyIdDetectorValidation(channel),
        ForwardCryptoKeyIdAnomalyFeedbackApproval(channel),
    ]
    await sinks[0].write(record)
