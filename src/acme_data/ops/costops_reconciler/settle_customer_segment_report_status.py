"""Settle customer segment report status: reads
acme.customers.v1.CustomerSegmentReportingService/ScheduleCustomerSegmentReport and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_reporting_service_pb2 as customers_v1_consent_record_reporting_service_pb2
from acme.customers.v1 import (
    consent_record_reporting_service_pb2_grpc as customers_v1_consent_record_reporting_service_pb2_grpc,
)
from acme.customers.v1 import (
    customer_segment_reporting_service_pb2 as customers_v1_customer_segment_reporting_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_reporting_service_pb2_grpc as customers_v1_customer_segment_reporting_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_query_service_pb2 as labeling_v1_annotation_query_service_pb2
from acme.labeling.v1 import annotation_query_service_pb2_grpc as labeling_v1_annotation_query_service_pb2_grpc
from acme.scheduling.v1 import scheduling_pb2 as scheduling_v1_scheduling_pb2
from acme.scheduling.v1 import shift_service_pb2 as scheduling_v1_shift_service_pb2
from acme.scheduling.v1 import shift_service_pb2_grpc as scheduling_v1_shift_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettleCustomerSegmentReportStatusRecord:
    """What settle_customer_segment_report_status keeps of each ScheduleCustomerSegmentReport response."""

    status: str
    timezone: str
    message: str
    report_id: str


class SettleCustomerSegmentReportStatusSink(Protocol):
    """Where settle_customer_segment_report_status hands each record."""

    async def write(self, record: SettleCustomerSegmentReportStatusRecord) -> None: ...


class SettleCustomerSegmentReportStatusConsentRecordReporting:
    """Hands records to acme.customers.v1.ConsentRecordReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_reporting_service_pb2_grpc.ConsentRecordReportingServiceStub(channel)

    async def write(self, record: SettleCustomerSegmentReportStatusRecord) -> None:
        await self.stub.GenerateConsentRecordReport(
            customers_v1_consent_record_reporting_service_pb2.GenerateConsentRecordReportRequest(
                reason=record.message,
            ),
            timeout=30,
        )


class SettleCustomerSegmentReportStatusShift:
    """Writes records to acme.scheduling.v1.ShiftService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = scheduling_v1_shift_service_pb2_grpc.ShiftServiceStub(channel)

    async def write(self, record: SettleCustomerSegmentReportStatusRecord) -> None:
        await self.stub.UpdateShift(
            scheduling_v1_shift_service_pb2.UpdateShiftRequest(
                shift=scheduling_v1_scheduling_pb2.Shift(title=record.status, shift_id=record.timezone),
            ),
            timeout=30,
        )


class SettleCustomerSegmentReportStatusAnnotationQuery:
    """Passes records to acme.labeling.v1.AnnotationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_query_service_pb2_grpc.AnnotationQueryServiceStub(channel)

    async def write(self, record: SettleCustomerSegmentReportStatusRecord) -> None:
        await self.stub.SummarizeAnnotations(
            labeling_v1_annotation_query_service_pb2.SummarizeAnnotationsRequest(
                reason=record.timezone,
                details=labeling_v1_annotation_query_service_pb2.SummarizeAnnotationsRequest.Details(
                    cron=record.report_id,
                ),
            ),
            timeout=30,
        )


class SettleCustomerSegmentReportStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: SettleCustomerSegmentReportStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def settle_customer_segment_report_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerSegmentReportingService/ScheduleCustomerSegmentReport and hands what it keeps
    to the sink of its kind.
    """
    upstream = customers_v1_customer_segment_reporting_service_pb2_grpc.CustomerSegmentReportingServiceStub(channel)
    reply = await upstream.ScheduleCustomerSegmentReport(
        customers_v1_customer_segment_reporting_service_pb2.ScheduleCustomerSegmentReportRequest(customer_segment_id="primary-settle-customer-segment-report-status"),
        timeout=30,
    )
    item = SettleCustomerSegmentReportStatusRecord(
        status=reply.result.status,
        timezone=reply.period.timezone,
        message=reply.result.message,
        report_id=reply.report_id,
    )
    await deliver_settle_customer_segment_report_status(channel, "shift", item)


async def deliver_settle_customer_segment_report_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: SettleCustomerSegmentReportStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: SettleCustomerSegmentReportStatusSink = SettleCustomerSegmentReportStatusLogOnly()
    if kind == "consent-record-reporting":
        sink = SettleCustomerSegmentReportStatusConsentRecordReporting(channel)
    elif kind == "shift":
        sink = SettleCustomerSegmentReportStatusShift(channel)
    elif kind == "annotation-query":
        sink = SettleCustomerSegmentReportStatusAnnotationQuery(channel)
    await sink.write(record)
