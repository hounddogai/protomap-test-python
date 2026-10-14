"""Hand off metric series message: reads acme.metrics.v1.MetricSeriesAdminService/RepairMetricSeries and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.compliance.v1 import compliance_case_query_service_pb2 as compliance_v1_compliance_case_query_service_pb2
from acme.compliance.v1 import (
    compliance_case_query_service_pb2_grpc as compliance_v1_compliance_case_query_service_pb2_grpc,
)
from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2 as featureflags_v1_feature_flag_validation_service_pb2,
)
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2_grpc as featureflags_v1_feature_flag_validation_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_validation_service_pb2 as labeling_v1_annotation_validation_service_pb2
from acme.labeling.v1 import (
    annotation_validation_service_pb2_grpc as labeling_v1_annotation_validation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class HandOffMetricSeriesMessageRecord:
    """What hand_off_metric_series_message keeps of each RepairMetricSeries response."""

    message: str
    result_message: str


class HandOffMetricSeriesMessageWriter(Protocol):
    """Where hand_off_metric_series_message hands each record."""

    async def write(self, record: HandOffMetricSeriesMessageRecord) -> None: ...


class HandOffMetricSeriesMessageDataSchemaApproval:
    """Writes records to acme.datasets.v1.DataSchemaApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)

    async def write(self, record: HandOffMetricSeriesMessageRecord) -> None:
        await self.stub.DelegateDataSchemaApproval(
            datasets_v1_data_schema_approval_service_pb2.DelegateDataSchemaApprovalRequest(
                details=datasets_v1_data_schema_approval_service_pb2.DelegateDataSchemaApprovalRequest.Details(
                    comment=record.message,
                ),
                data_schema_id=record.result_message,
            ),
            timeout=30,
        )


class HandOffMetricSeriesMessageComplianceCaseQuery:
    """Writes records to acme.compliance.v1.ComplianceCaseQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = compliance_v1_compliance_case_query_service_pb2_grpc.ComplianceCaseQueryServiceStub(channel)

    async def write(self, record: HandOffMetricSeriesMessageRecord) -> None:
        await self.stub.SummarizeComplianceCases(
            compliance_v1_compliance_case_query_service_pb2.SummarizeComplianceCasesRequest(
                compliance_case_id=record.result_message,
                details=compliance_v1_compliance_case_query_service_pb2.SummarizeComplianceCasesRequest.Details(
                    format=record.message,
                ),
            ),
            timeout=30,
        )


class HandOffMetricSeriesMessageFeatureFlagValidation:
    """Passes records to acme.featureflags.v1.FeatureFlagValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_validation_service_pb2_grpc.FeatureFlagValidationServiceStub(channel)

    async def write(self, record: HandOffMetricSeriesMessageRecord) -> None:
        await self.stub.LintFeatureFlags(
            featureflags_v1_feature_flag_validation_service_pb2.LintFeatureFlagsRequest(
                reason=record.result_message,
                feature_flag_id=record.message,
            ),
            timeout=30,
        )


class HandOffMetricSeriesMessageAnnotationValidation:
    """Writes records to acme.labeling.v1.AnnotationValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_validation_service_pb2_grpc.AnnotationValidationServiceStub(channel)

    async def write(self, record: HandOffMetricSeriesMessageRecord) -> None:
        await self.stub.LintAnnotations(
            labeling_v1_annotation_validation_service_pb2.LintAnnotationsRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(correlation_id=record.message),
            ),
            timeout=30,
        )


async def hand_off_metric_series_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricSeriesAdminService/RepairMetricSeries and hands what it keeps to the sink of its
    kind.
    """
    origin = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)
    reply = await origin.RepairMetricSeries(
        metrics_v1_metric_series_admin_service_pb2.RepairMetricSeriesRequest(metric_series_id="live-hand-off-metric-series-message"),
        timeout=30,
    )
    row = HandOffMetricSeriesMessageRecord(
        message=normalize(reply.outcome.message),
        result_message=normalize(reply.result.message),
    )
    sinks: dict[str, HandOffMetricSeriesMessageWriter] = {
        "data-schema-approval": HandOffMetricSeriesMessageDataSchemaApproval(channel),
        "compliance-case-query": HandOffMetricSeriesMessageComplianceCaseQuery(channel),
        "feature-flag-validation": HandOffMetricSeriesMessageFeatureFlagValidation(channel),
        "annotation-validation": HandOffMetricSeriesMessageAnnotationValidation(channel),
    }
    await route_hand_off_metric_series_message(row, "compliance-case-query", sinks)


async def route_hand_off_metric_series_message(
    record: HandOffMetricSeriesMessageRecord,
    kind: str,
    sinks: dict[str,
    HandOffMetricSeriesMessageWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].write(record)
