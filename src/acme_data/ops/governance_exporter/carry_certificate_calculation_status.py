"""Carry certificate calculation status: reads
acme.certificates.v1.CertificateCalculationService/ExplainCertificateCalculation and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2 as analytics_v1_analytics_report_approval_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2_grpc as analytics_v1_analytics_report_approval_service_pb2_grpc,
)
from acme.certificates.v1 import (
    certificate_calculation_service_pb2 as certificates_v1_certificate_calculation_service_pb2,
)
from acme.certificates.v1 import (
    certificate_calculation_service_pb2_grpc as certificates_v1_certificate_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2 as featurestore_v1_feature_value_validation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2_grpc as featurestore_v1_feature_value_validation_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.learning.v1 import course_query_service_pb2 as learning_v1_course_query_service_pb2
from acme.learning.v1 import course_query_service_pb2_grpc as learning_v1_course_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryCertificateCalculationStatusRecord:
    """What carry_certificate_calculation_status keeps of each ExplainCertificateCalculation response."""

    status: str
    reference_id: str
    message: str
    notes: str


class CarryCertificateCalculationStatusDestination(Protocol):
    """Where carry_certificate_calculation_status hands each record."""

    async def forward(self, record: CarryCertificateCalculationStatusRecord) -> None: ...


class CarryCertificateCalculationStatusFeatureValueValidation:
    """Passes records to acme.featurestore.v1.FeatureValueValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_validation_service_pb2_grpc.FeatureValueValidationServiceStub(channel)

    async def forward(self, record: CarryCertificateCalculationStatusRecord) -> None:
        await self.stub.ExplainFeatureValueDecision(
            featurestore_v1_feature_value_validation_service_pb2.ExplainFeatureValueDecisionRequest(
                feature_value=featurestore_v1_featurestore_pb2.FeatureValue(
                    kind=record.notes,
                    feature_value_id=record.reference_id,
                ),
                feature_value_id=record.status,
            ),
            timeout=10,
        )


class CarryCertificateCalculationStatusAnalyticsReportApproval:
    """Writes records to acme.analytics.v1.AnalyticsReportApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_approval_service_pb2_grpc.AnalyticsReportApprovalServiceStub(channel)

    @retry_transient
    async def forward(self, record: CarryCertificateCalculationStatusRecord) -> None:
        await self.stub.RejectAnalyticsReport(
            analytics_v1_analytics_report_approval_service_pb2.RejectAnalyticsReportRequest(
                analytics_report=analytics_v1_analytics_pb2.AnalyticsReport(notes=record.reference_id),
                reason=record.notes,
                details=analytics_v1_analytics_report_approval_service_pb2.RejectAnalyticsReportRequest.Details(
                    comment=record.status,
                ),
            ),
            timeout=10,
        )


class CarryCertificateCalculationStatusCourseQuery:
    """Hands records to acme.learning.v1.CourseQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = learning_v1_course_query_service_pb2_grpc.CourseQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: CarryCertificateCalculationStatusRecord) -> None:
        await self.stub.FindCourses(
            learning_v1_course_query_service_pb2.FindCoursesRequest(
                filter=learning_v1_course_query_service_pb2.FindCoursesRequest.Filter(query=record.reference_id),
            ),
            timeout=10,
        )


async def carry_certificate_calculation_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.certificates.v1.CertificateCalculationService/ExplainCertificateCalculation and hands what it
    keeps to the sink of its kind.
    """
    origin = certificates_v1_certificate_calculation_service_pb2_grpc.CertificateCalculationServiceStub(channel)
    found = await origin.ExplainCertificateCalculation(
        certificates_v1_certificate_calculation_service_pb2.ExplainCertificateCalculationRequest(certificate_id="default-carry-certificate-calculation-status"),
        timeout=10,
    )
    item = CarryCertificateCalculationStatusRecord(
        status=found.outcome.status,
        reference_id=found.outcome.reference_id,
        message=found.outcome.message,
        notes=found.certificate.notes,
    )
    await act_on_carry_certificate_calculation_status(channel, "course-query", item)


async def act_on_carry_certificate_calculation_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryCertificateCalculationStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "feature-value-validation": lambda: CarryCertificateCalculationStatusFeatureValueValidation(channel).forward(record),
        "analytics-report-approval": lambda: CarryCertificateCalculationStatusAnalyticsReportApproval(channel).forward(record),
        "course-query": lambda: CarryCertificateCalculationStatusCourseQuery(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
