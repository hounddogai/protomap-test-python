"""Export impact id: reads acme.lineage.v1.ImpactCalculationService/QuoteImpact and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_calculation_service_pb2 as admissions_v1_admission_calculation_service_pb2
from acme.admissions.v1 import (
    admission_calculation_service_pb2_grpc as admissions_v1_admission_calculation_service_pb2_grpc,
)
from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import (
    analytics_report_validation_service_pb2 as analytics_v1_analytics_report_validation_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_validation_service_pb2_grpc as analytics_v1_analytics_report_validation_service_pb2_grpc,
)
from acme.customers.v1 import (
    customer_segment_validation_service_pb2 as customers_v1_customer_segment_validation_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_validation_service_pb2_grpc as customers_v1_customer_segment_validation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.lineage.v1 import impact_calculation_service_pb2 as lineage_v1_impact_calculation_service_pb2
from acme.lineage.v1 import impact_calculation_service_pb2_grpc as lineage_v1_impact_calculation_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportImpactIdRecord:
    """What export_impact_id keeps of each QuoteImpact response."""

    impact_id: str
    subject: str
    currency_code: str
    correlation_id: str


class ExportImpactIdWriter(Protocol):
    """Where export_impact_id hands each record."""

    async def apply(self, record: ExportImpactIdRecord) -> None: ...


class ExportImpactIdAnalyticsReportValidation:
    """Sends records to acme.analytics.v1.AnalyticsReportValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_validation_service_pb2_grpc.AnalyticsReportValidationServiceStub(
            channel,
        )

    async def apply(self, record: ExportImpactIdRecord) -> None:
        await self.stub.ScoreAnalyticsReport(
            analytics_v1_analytics_report_validation_service_pb2.ScoreAnalyticsReportRequest(
                reason=record.subject,
                analytics_report=analytics_v1_analytics_pb2.AnalyticsReport(number=record.correlation_id),
            ),
            timeout=5,
        )


class ExportImpactIdAdmissionCalculation:
    """Writes records to acme.admissions.v1.AdmissionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_calculation_service_pb2_grpc.AdmissionCalculationServiceStub(channel)

    async def apply(self, record: ExportImpactIdRecord) -> None:
        await self.stub.RecalculateAdmissions(
            admissions_v1_admission_calculation_service_pb2.RecalculateAdmissionsRequest(
                admission_id=record.impact_id,
            ),
            timeout=5,
        )


class ExportImpactIdCustomerSegmentValidation:
    """Sends records to acme.customers.v1.CustomerSegmentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_validation_service_pb2_grpc.CustomerSegmentValidationServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: ExportImpactIdRecord) -> None:
        await self.stub.PreviewCustomerSegment(
            customers_v1_customer_segment_validation_service_pb2.PreviewCustomerSegmentRequest(
                customer_segment=customers_v1_customers_pb2.CustomerSegment(customer_segment_id=record.subject),
            ),
            timeout=5,
        )


async def export_impact_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.ImpactCalculationService/QuoteImpact and hands what it keeps to the sink of its kind."""
    upstream = lineage_v1_impact_calculation_service_pb2_grpc.ImpactCalculationServiceStub(channel)
    response = await upstream.QuoteImpact(
        lineage_v1_impact_calculation_service_pb2.QuoteImpactRequest(reason="nightly-export-impact-id"),
        timeout=5,
    )
    record = ExportImpactIdRecord(
        impact_id=normalize(response.impact.impact_id),
        subject=response.impact.subject,
        currency_code=response.breakdown.currency_code,
        correlation_id=normalize(response.result.correlation_id),
    )
    sinks: dict[str, ExportImpactIdWriter] = {
        "analytics-report-validation": ExportImpactIdAnalyticsReportValidation(channel),
        "admission-calculation": ExportImpactIdAdmissionCalculation(channel),
        "customer-segment-validation": ExportImpactIdCustomerSegmentValidation(channel),
    }
    await route_export_impact_id(record, "admission-calculation", sinks)


async def route_export_impact_id(
    record: ExportImpactIdRecord,
    kind: str,
    sinks: dict[str,
    ExportImpactIdWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.apply(record)
