"""Relay patient rates id: reads acme.patients.v1.PatientCalculationService/GetPatientRates and hands what it keeps
to acme.customers.v1.CustomerSegmentReportingService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.customers.v1 import (
    customer_segment_reporting_service_pb2 as customers_v1_customer_segment_reporting_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_reporting_service_pb2_grpc as customers_v1_customer_segment_reporting_service_pb2_grpc,
)
from acme.patients.v1 import patient_calculation_service_pb2 as patients_v1_patient_calculation_service_pb2
from acme.patients.v1 import patient_calculation_service_pb2_grpc as patients_v1_patient_calculation_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayPatientRatesIdRecord:
    """What relay_patient_rates_id keeps of each GetPatientRates response."""

    correlation_id: str
    patient_id: str
    message: str
    status: str


class RelayPatientRatesIdCustomerSegmentReporting:
    """Passes records to acme.customers.v1.CustomerSegmentReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_reporting_service_pb2_grpc.CustomerSegmentReportingServiceStub(
            channel,
        )

    async def push(self, record: RelayPatientRatesIdRecord) -> None:
        await self.stub.GenerateCustomerSegmentReport(
            customers_v1_customer_segment_reporting_service_pb2.GenerateCustomerSegmentReportRequest(
                customer_segment_id=record.status,
                reason=record.correlation_id,
            ),
            timeout=5,
        )


async def relay_patient_rates_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.patients.v1.PatientCalculationService/GetPatientRates and hands what it keeps to
    acme.customers.v1.CustomerSegmentReportingService.
    """
    origin = patients_v1_patient_calculation_service_pb2_grpc.PatientCalculationServiceStub(channel)
    found = await origin.GetPatientRates(
        patients_v1_patient_calculation_service_pb2.GetPatientRatesRequest(patient_id="main-relay-patient-rates-id"),
        timeout=5,
    )
    record = RelayPatientRatesIdRecord(
        correlation_id=normalize(found.result.correlation_id),
        patient_id=found.patient.patient_id,
        message=found.result.message,
        status=normalize(found.result.status),
    )
    await RelayPatientRatesIdCustomerSegmentReporting(channel).push(record)
