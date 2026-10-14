"""Carry ticket status: reads acme.helpdesk.v1.TicketService/DeleteTicket and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.helpdesk.v1 import ticket_service_pb2 as helpdesk_v1_ticket_service_pb2
from acme.helpdesk.v1 import ticket_service_pb2_grpc as helpdesk_v1_ticket_service_pb2_grpc
from acme.metrics.v1 import metric_series_export_service_pb2 as metrics_v1_metric_series_export_service_pb2
from acme.metrics.v1 import metric_series_export_service_pb2_grpc as metrics_v1_metric_series_export_service_pb2_grpc
from acme.payroll.v1 import pay_run_calculation_service_pb2 as payroll_v1_pay_run_calculation_service_pb2
from acme.payroll.v1 import pay_run_calculation_service_pb2_grpc as payroll_v1_pay_run_calculation_service_pb2_grpc
from acme.payroll.v1 import payroll_pb2 as payroll_v1_payroll_pb2
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2 as prescriptions_v1_prescription_calculation_service_pb2,
)
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2_grpc as prescriptions_v1_prescription_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryTicketStatusRecord:
    """What carry_ticket_status keeps of each DeleteTicket response."""

    status: str
    correlation_id: str
    message: str


class CarryTicketStatusTarget(Protocol):
    """Where carry_ticket_status hands each record."""

    async def send(self, record: CarryTicketStatusRecord) -> None: ...


class CarryTicketStatusPrescriptionCalculation:
    """Sends records to acme.prescriptions.v1.PrescriptionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_calculation_service_pb2_grpc.PrescriptionCalculationServiceStub(
            channel,
        )

    async def send(self, record: CarryTicketStatusRecord) -> None:
        await self.stub.CalculatePrescription(
            prescriptions_v1_prescription_calculation_service_pb2.CalculatePrescriptionRequest(
                prescription_id=record.message,
            ),
            timeout=10,
        )


class CarryTicketStatusMetricSeriesExport:
    """Passes records to acme.metrics.v1.MetricSeriesExportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_export_service_pb2_grpc.MetricSeriesExportServiceStub(channel)

    async def send(self, record: CarryTicketStatusRecord) -> None:
        await self.stub.ShareMetricSeriesExport(
            metrics_v1_metric_series_export_service_pb2.ShareMetricSeriesExportRequest(
                reason=record.message,
                details=metrics_v1_metric_series_export_service_pb2.ShareMetricSeriesExportRequest.Details(
                    channel=record.status,
                ),
            ),
            timeout=10,
        )


class CarryTicketStatusPayRunCalculation:
    """Passes records to acme.payroll.v1.PayRunCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = payroll_v1_pay_run_calculation_service_pb2_grpc.PayRunCalculationServiceStub(channel)

    @retry_transient
    async def send(self, record: CarryTicketStatusRecord) -> None:
        await self.stub.ComparePayRunOptions(
            payroll_v1_pay_run_calculation_service_pb2.ComparePayRunOptionsRequest(
                details=payroll_v1_pay_run_calculation_service_pb2.ComparePayRunOptionsRequest.Details(
                    currency_code=record.message,
                ),
                reason=record.status,
                pay_run=payroll_v1_payroll_pb2.PayRun(number=record.correlation_id),
            ),
            timeout=10,
        )


class CarryTicketStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: CarryTicketStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def carry_ticket_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.helpdesk.v1.TicketService/DeleteTicket and hands what it keeps to the sink of its kind."""
    origin = helpdesk_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)
    found = await origin.DeleteTicket(
        helpdesk_v1_ticket_service_pb2.DeleteTicketRequest(etag="default-carry-ticket-status"),
        timeout=10,
    )
    row = CarryTicketStatusRecord(
        status=found.result.status,
        correlation_id=found.result.correlation_id,
        message=found.result.message,
    )
    await dispatch_carry_ticket_status(channel, "metric-series-export", row)


async def dispatch_carry_ticket_status(channel: grpc.aio.Channel, kind: str, record: CarryTicketStatusRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = CarryTicketStatusLogOnly().send
    if kind == "prescription-calculation":
        write = CarryTicketStatusPrescriptionCalculation(channel).send
    elif kind == "metric-series-export":
        write = CarryTicketStatusMetricSeriesExport(channel).send
    elif kind == "pay-run-calculation":
        write = CarryTicketStatusPayRunCalculation(channel).send
    await write(record)
