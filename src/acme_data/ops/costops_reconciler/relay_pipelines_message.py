"""Relay pipelines message: reads acme.pipelines.v1.PipelineQueryService/SuggestPipelines and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_approval_service_pb2 as analytics_v1_cohort_approval_service_pb2
from acme.analytics.v1 import cohort_approval_service_pb2_grpc as analytics_v1_cohort_approval_service_pb2_grpc
from acme.patients.v1 import patient_calculation_service_pb2 as patients_v1_patient_calculation_service_pb2
from acme.patients.v1 import patient_calculation_service_pb2_grpc as patients_v1_patient_calculation_service_pb2_grpc
from acme.patients.v1 import patient_query_service_pb2 as patients_v1_patient_query_service_pb2
from acme.patients.v1 import patient_query_service_pb2_grpc as patients_v1_patient_query_service_pb2_grpc
from acme.patients.v1 import patients_pb2 as patients_v1_patients_pb2
from acme.pipelines.v1 import pipeline_query_service_pb2 as pipelines_v1_pipeline_query_service_pb2
from acme.pipelines.v1 import pipeline_query_service_pb2_grpc as pipelines_v1_pipeline_query_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RelayPipelinesMessageRecord:
    """What relay_pipelines_message keeps of each SuggestPipelines response."""

    message: str
    status: str
    correlation_id: str


class RelayPipelinesMessageWriter(Protocol):
    """Where relay_pipelines_message hands each record."""

    async def write(self, record: RelayPipelinesMessageRecord) -> None: ...


class RelayPipelinesMessagePatientCalculation:
    """Hands records to acme.patients.v1.PatientCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_calculation_service_pb2_grpc.PatientCalculationServiceStub(channel)

    async def write(self, record: RelayPipelinesMessageRecord) -> None:
        await self.stub.ExplainPatientCalculation(
            patients_v1_patient_calculation_service_pb2.ExplainPatientCalculationRequest(
                reason=record.message,
                patient_id=record.status,
                patient=patients_v1_patients_pb2.Patient(patient_id=record.correlation_id),
            ),
            timeout=15,
        )


class RelayPipelinesMessageCohortApproval:
    """Writes records to acme.analytics.v1.CohortApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_approval_service_pb2_grpc.CohortApprovalServiceStub(channel)

    async def write(self, record: RelayPipelinesMessageRecord) -> None:
        await self.stub.SubmitCohort(
            analytics_v1_cohort_approval_service_pb2.SubmitCohortRequest(
                cohort=analytics_v1_analytics_pb2.Cohort(description=record.correlation_id),
                reason=record.message,
            ),
            timeout=15,
        )


class RelayPipelinesMessagePatientQuery:
    """Passes records to acme.patients.v1.PatientQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_query_service_pb2_grpc.PatientQueryServiceStub(channel)

    async def write(self, record: RelayPipelinesMessageRecord) -> None:
        await self.stub.PeekPatient(
            patients_v1_patient_query_service_pb2.PeekPatientRequest(
                patient_id=record.status,
            ),
            timeout=15,
        )


class RelayPipelinesMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: RelayPipelinesMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def relay_pipelines_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineQueryService/SuggestPipelines and hands what it keeps to the sink of its kind."""
    origin = pipelines_v1_pipeline_query_service_pb2_grpc.PipelineQueryServiceStub(channel)
    found = await origin.SuggestPipelines(
        pipelines_v1_pipeline_query_service_pb2.SuggestPipelinesRequest(order_by="live-relay-pipelines-message"),
        timeout=15,
    )
    record = RelayPipelinesMessageRecord(
        message=found.result.message,
        status=found.result.status,
        correlation_id=found.result.correlation_id,
    )
    await dispatch_relay_pipelines_message(channel, "patient-query", record)


async def dispatch_relay_pipelines_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: RelayPipelinesMessageRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = RelayPipelinesMessageLogOnly().write
    if kind == "patient-calculation":
        write = RelayPipelinesMessagePatientCalculation(channel).write
    elif kind == "cohort-approval":
        write = RelayPipelinesMessageCohortApproval(channel).write
    elif kind == "patient-query":
        write = RelayPipelinesMessagePatientQuery(channel).write
    await write(record)
