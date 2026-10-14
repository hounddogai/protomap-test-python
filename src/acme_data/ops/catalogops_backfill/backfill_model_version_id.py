"""Backfill model version id: reads acme.modelregistry.v1.ModelVersionApprovalService/SubmitModelVersion and hands
what it keeps to acme.telematics.v1.TelemetryReadingCalculationService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.modelregistry.v1 import (
    model_version_approval_service_pb2 as modelregistry_v1_model_version_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_approval_service_pb2_grpc as modelregistry_v1_model_version_approval_service_pb2_grpc,
)
from acme.telematics.v1 import telematics_pb2 as telematics_v1_telematics_pb2
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2 as telematics_v1_telemetry_reading_calculation_service_pb2,
)
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2_grpc as telematics_v1_telemetry_reading_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillModelVersionIdRecord:
    """What backfill_model_version_id keeps of each SubmitModelVersion response."""

    model_version_id: str
    correlation_id: str


class BackfillModelVersionIdTelemetryReadingCalculation:
    """Writes records to acme.telematics.v1.TelemetryReadingCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telematics_v1_telemetry_reading_calculation_service_pb2_grpc.TelemetryReadingCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def send(self, record: BackfillModelVersionIdRecord) -> None:
        await self.stub.CompareTelemetryReadingOptions(
            telematics_v1_telemetry_reading_calculation_service_pb2.CompareTelemetryReadingOptionsRequest(
                details=telematics_v1_telemetry_reading_calculation_service_pb2.CompareTelemetryReadingOptionsRequest.Details(
                    currency_code=record.correlation_id,
                ),
                telemetry_reading=telematics_v1_telematics_pb2.TelemetryReading(correlation_id=record.model_version_id),
            ),
            timeout=30,
        )


async def backfill_model_version_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionApprovalService/SubmitModelVersion and hands what it keeps to
    acme.telematics.v1.TelemetryReadingCalculationService.
    """
    origin = modelregistry_v1_model_version_approval_service_pb2_grpc.ModelVersionApprovalServiceStub(channel)
    reply = await origin.SubmitModelVersion(
        modelregistry_v1_model_version_approval_service_pb2.SubmitModelVersionRequest(model_version_id="main-backfill-model-version-id"),
        timeout=30,
    )
    entry = BackfillModelVersionIdRecord(
        model_version_id=reply.model_version.model_version_id,
        correlation_id=reply.result.correlation_id,
    )
    await BackfillModelVersionIdTelemetryReadingCalculation(channel).send(entry)
