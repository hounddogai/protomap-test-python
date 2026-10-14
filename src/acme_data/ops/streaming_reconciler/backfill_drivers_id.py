"""Backfill drivers id: reads acme.drivers.v1.DriverQueryService/BrowseDrivers and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import (
    analytics_report_validation_service_pb2 as analytics_v1_analytics_report_validation_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_validation_service_pb2_grpc as analytics_v1_analytics_report_validation_service_pb2_grpc,
)
from acme.customers.v1 import (
    customer_segment_calculation_service_pb2 as customers_v1_customer_segment_calculation_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_calculation_service_pb2_grpc as customers_v1_customer_segment_calculation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.drivers.v1 import driver_query_service_pb2 as drivers_v1_driver_query_service_pb2
from acme.drivers.v1 import driver_query_service_pb2_grpc as drivers_v1_driver_query_service_pb2_grpc
from acme.patients.v1 import patient_query_service_pb2 as patients_v1_patient_query_service_pb2
from acme.patients.v1 import patient_query_service_pb2_grpc as patients_v1_patient_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillDriversIdRecord:
    """What backfill_drivers_id keeps of each BrowseDrivers response."""

    correlation_id: str
    next_page_token: str
    message: str


class BackfillDriversIdWriter(Protocol):
    """Where backfill_drivers_id hands each record."""

    async def write(self, record: BackfillDriversIdRecord) -> None: ...


class BackfillDriversIdAnalyticsReportValidation:
    """Writes records to acme.analytics.v1.AnalyticsReportValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_validation_service_pb2_grpc.AnalyticsReportValidationServiceStub(
            channel,
        )

    async def write(self, record: BackfillDriversIdRecord) -> None:
        await self.stub.LintAnalyticsReports(
            analytics_v1_analytics_report_validation_service_pb2.LintAnalyticsReportsRequest(
                analytics_report=analytics_v1_analytics_pb2.AnalyticsReport(number=record.next_page_token),
                reason=record.message,
                analytics_report_id=record.correlation_id,
            ),
            timeout=30,
        )


class BackfillDriversIdCustomerSegmentCalculation:
    """Passes records to acme.customers.v1.CustomerSegmentCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_calculation_service_pb2_grpc.CustomerSegmentCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def write(self, record: BackfillDriversIdRecord) -> None:
        await self.stub.ExplainCustomerSegmentCalculation(
            customers_v1_customer_segment_calculation_service_pb2.ExplainCustomerSegmentCalculationRequest(
                customer_segment=customers_v1_customers_pb2.CustomerSegment(name=record.next_page_token),
                details=customers_v1_customer_segment_calculation_service_pb2.ExplainCustomerSegmentCalculationRequest.Details(
                    locale=record.correlation_id,
                ),
                customer_segment_id=record.message,
            ),
            timeout=30,
        )


class BackfillDriversIdPipelineRunApproval:
    """Writes records to acme.pipelines.v1.PipelineRunApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)

    async def write(self, record: BackfillDriversIdRecord) -> None:
        await self.stub.RecallPipelineRun(
            pipelines_v1_pipeline_run_approval_service_pb2.RecallPipelineRunRequest(
                reason=record.message,
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(pipeline_run_id=record.next_page_token),
                details=pipelines_v1_pipeline_run_approval_service_pb2.RecallPipelineRunRequest.Details(
                    comment=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class BackfillDriversIdPatientQuery:
    """Sends records to acme.patients.v1.PatientQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_query_service_pb2_grpc.PatientQueryServiceStub(channel)

    async def write(self, record: BackfillDriversIdRecord) -> None:
        await self.stub.FindPatients(
            patients_v1_patient_query_service_pb2.FindPatientsRequest(
                filter=patients_v1_patient_query_service_pb2.FindPatientsRequest.Filter(
                    owner_id=record.next_page_token,
                ),
                order_by=record.correlation_id,
            ),
            timeout=30,
        )


async def backfill_drivers_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.drivers.v1.DriverQueryService/BrowseDrivers and hands what it keeps to the sink of its kind."""
    upstream = drivers_v1_driver_query_service_pb2_grpc.DriverQueryServiceStub(channel)
    reply = await upstream.BrowseDrivers(
        drivers_v1_driver_query_service_pb2.BrowseDriversRequest(order_by="default-backfill-drivers-id"),
        timeout=30,
    )
    record = BackfillDriversIdRecord(
        correlation_id=reply.result.correlation_id,
        next_page_token=reply.page_info.next_page_token,
        message=reply.result.message,
    )
    sinks: list[BackfillDriversIdWriter] = [
        BackfillDriversIdAnalyticsReportValidation(channel),
        BackfillDriversIdCustomerSegmentCalculation(channel),
        BackfillDriversIdPipelineRunApproval(channel),
        BackfillDriversIdPatientQuery(channel),
    ]
    await sinks[3].write(record)
