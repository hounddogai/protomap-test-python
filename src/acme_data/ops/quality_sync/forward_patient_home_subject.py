"""Forward patient home subject: reads acme.patientapp.v1.PatientHomeService/ClonePatientHome and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import notebook_service_pb2 as datahub_v1_notebook_service_pb2
from acme.datahub.v1 import notebook_service_pb2_grpc as datahub_v1_notebook_service_pb2_grpc
from acme.patientapp.v1 import patient_home_service_pb2 as patientapp_v1_patient_home_service_pb2
from acme.patientapp.v1 import patient_home_service_pb2_grpc as patientapp_v1_patient_home_service_pb2_grpc
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2 as recommendations_v1_interaction_lifecycle_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_lifecycle_service_pb2_grpc as recommendations_v1_interaction_lifecycle_service_pb2_grpc,
)
from acme.telematics.v1 import telemetry_reading_service_pb2 as telematics_v1_telemetry_reading_service_pb2
from acme.telematics.v1 import telemetry_reading_service_pb2_grpc as telematics_v1_telemetry_reading_service_pb2_grpc


@dataclass(frozen=True)
class ForwardPatientHomeSubjectRecord:
    """What forward_patient_home_subject keeps of each ClonePatientHome response."""

    subject: str
    correlation_id: str
    message: str


class ForwardPatientHomeSubjectSink(Protocol):
    """Where forward_patient_home_subject hands each record."""

    async def write(self, record: ForwardPatientHomeSubjectRecord) -> None: ...


class ForwardPatientHomeSubjectNotebook:
    """Hands records to acme.datahub.v1.NotebookService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_service_pb2_grpc.NotebookServiceStub(channel)

    async def write(self, record: ForwardPatientHomeSubjectRecord) -> None:
        await self.stub.DeleteNotebook(
            datahub_v1_notebook_service_pb2.DeleteNotebookRequest(
                notebook_id=record.correlation_id,
            ),
            timeout=15,
        )


class ForwardPatientHomeSubjectInteractionLifecycle:
    """Writes records to acme.recommendations.v1.InteractionLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_lifecycle_service_pb2_grpc.InteractionLifecycleServiceStub(channel)

    async def write(self, record: ForwardPatientHomeSubjectRecord) -> None:
        await self.stub.ExpireInteraction(
            recommendations_v1_interaction_lifecycle_service_pb2.ExpireInteractionRequest(
                reason=record.message,
                details=recommendations_v1_interaction_lifecycle_service_pb2.ExpireInteractionRequest.Details(
                    reason_code=record.subject,
                ),
            ),
            timeout=15,
        )


class ForwardPatientHomeSubjectTelemetryReading:
    """Passes records to acme.telematics.v1.TelemetryReadingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telematics_v1_telemetry_reading_service_pb2_grpc.TelemetryReadingServiceStub(channel)

    async def write(self, record: ForwardPatientHomeSubjectRecord) -> None:
        await self.stub.DeleteTelemetryReading(
            telematics_v1_telemetry_reading_service_pb2.DeleteTelemetryReadingRequest(
                etag=record.message,
                telemetry_reading_id=record.correlation_id,
            ),
            timeout=15,
        )


async def forward_patient_home_subject(channel: grpc.aio.Channel) -> None:
    """Reads acme.patientapp.v1.PatientHomeService/ClonePatientHome and hands what it keeps to the sink of its kind."""
    upstream = patientapp_v1_patient_home_service_pb2_grpc.PatientHomeServiceStub(channel)
    response = await upstream.ClonePatientHome(
        patientapp_v1_patient_home_service_pb2.ClonePatientHomeRequest(request_id="primary-forward-patient-home-subject"),
        timeout=15,
    )
    row = ForwardPatientHomeSubjectRecord(
        subject=response.patient_home.subject,
        correlation_id=response.result.correlation_id,
        message=response.result.message,
    )
    sinks: list[ForwardPatientHomeSubjectSink] = [
        ForwardPatientHomeSubjectNotebook(channel),
        ForwardPatientHomeSubjectInteractionLifecycle(channel),
        ForwardPatientHomeSubjectTelemetryReading(channel),
    ]
    await sinks[1].write(row)
