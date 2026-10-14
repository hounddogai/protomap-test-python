"""Carry users status: reads acme.identity.v1.UserQueryService/ResolveUsers and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.checkout.v1 import checkout_pb2 as checkout_v1_checkout_pb2
from acme.checkout.v1 import checkout_session_service_pb2 as checkout_v1_checkout_session_service_pb2
from acme.checkout.v1 import checkout_session_service_pb2_grpc as checkout_v1_checkout_session_service_pb2_grpc
from acme.identity.v1 import user_query_service_pb2 as identity_v1_user_query_service_pb2
from acme.identity.v1 import user_query_service_pb2_grpc as identity_v1_user_query_service_pb2_grpc
from acme.patients.v1 import patient_calculation_service_pb2 as patients_v1_patient_calculation_service_pb2
from acme.patients.v1 import patient_calculation_service_pb2_grpc as patients_v1_patient_calculation_service_pb2_grpc
from acme.patients.v1 import patient_service_pb2 as patients_v1_patient_service_pb2
from acme.patients.v1 import patient_service_pb2_grpc as patients_v1_patient_service_pb2_grpc
from acme.patients.v1 import patients_pb2 as patients_v1_patients_pb2
from acme.pipelines.v1 import pipeline_run_reporting_service_pb2 as pipelines_v1_pipeline_run_reporting_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_reporting_service_pb2_grpc as pipelines_v1_pipeline_run_reporting_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryUsersStatusRecord:
    """What carry_users_status keeps of each ResolveUsers response."""

    status: str
    correlation_id: str
    next_page_token: str


class CarryUsersStatusSink(Protocol):
    """Where carry_users_status hands each record."""

    async def deliver(self, record: CarryUsersStatusRecord) -> None: ...


class CarryUsersStatusPatientCalculation:
    """Sends records to acme.patients.v1.PatientCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_calculation_service_pb2_grpc.PatientCalculationServiceStub(channel)

    async def deliver(self, record: CarryUsersStatusRecord) -> None:
        await self.stub.CalculatePatient(
            patients_v1_patient_calculation_service_pb2.CalculatePatientRequest(
                patient=patients_v1_patients_pb2.Patient(patient_id=record.correlation_id),
                details=patients_v1_patient_calculation_service_pb2.CalculatePatientRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=5,
        )


class CarryUsersStatusPatient:
    """Passes records to acme.patients.v1.PatientService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_service_pb2_grpc.PatientServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryUsersStatusRecord) -> None:
        await self.stub.CreatePatient(
            patients_v1_patient_service_pb2.CreatePatientRequest(
                request_id=record.correlation_id,
                patient=patients_v1_patients_pb2.Patient(patient_id=record.next_page_token),
            ),
            timeout=5,
        )


class CarryUsersStatusPipelineRunReporting:
    """Passes records to acme.pipelines.v1.PipelineRunReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_reporting_service_pb2_grpc.PipelineRunReportingServiceStub(channel)

    async def deliver(self, record: CarryUsersStatusRecord) -> None:
        await self.stub.FetchPipelineRunReport(
            pipelines_v1_pipeline_run_reporting_service_pb2.FetchPipelineRunReportRequest(
                pipeline_run_id=record.correlation_id,
            ),
            timeout=5,
        )


class CarryUsersStatusCheckoutSession:
    """Writes records to acme.checkout.v1.CheckoutSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = checkout_v1_checkout_session_service_pb2_grpc.CheckoutSessionServiceStub(channel)

    async def deliver(self, record: CarryUsersStatusRecord) -> None:
        await self.stub.CreateCheckoutSession(
            checkout_v1_checkout_session_service_pb2.CreateCheckoutSessionRequest(
                checkout_session=checkout_v1_checkout_pb2.CheckoutSession(
                    number=record.status,
                    checkout_session_id=record.correlation_id,
                ),
            ),
            timeout=5,
        )


async def carry_users_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.identity.v1.UserQueryService/ResolveUsers and hands what it keeps to the sink of its kind."""
    reader = identity_v1_user_query_service_pb2_grpc.UserQueryServiceStub(channel)
    response = await reader.ResolveUsers(identity_v1_user_query_service_pb2.ResolveUsersRequest(), timeout=5)
    entry = CarryUsersStatusRecord(
        status=response.result.status,
        correlation_id=normalize(response.result.correlation_id),
        next_page_token=normalize(response.page_info.next_page_token),
    )
    sinks: dict[str, CarryUsersStatusSink] = {
        "patient-calculation": CarryUsersStatusPatientCalculation(channel),
        "patient": CarryUsersStatusPatient(channel),
        "pipeline-run-reporting": CarryUsersStatusPipelineRunReporting(channel),
        "checkout-session": CarryUsersStatusCheckoutSession(channel),
    }
    for kind, sink in sinks.items():
        if kind != "checkout-session":
            continue
        await sink.deliver(entry)
