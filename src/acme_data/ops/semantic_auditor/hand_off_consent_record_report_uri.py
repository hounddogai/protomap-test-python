"""Hand off consent record report uri: reads
acme.customers.v1.ConsentRecordReportingService/GenerateConsentRecordReport and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomaly_approval_service_pb2 as anomalies_v1_anomaly_approval_service_pb2
from acme.anomalies.v1 import anomaly_approval_service_pb2_grpc as anomalies_v1_anomaly_approval_service_pb2_grpc
from acme.customers.v1 import consent_record_reporting_service_pb2 as customers_v1_consent_record_reporting_service_pb2
from acme.customers.v1 import (
    consent_record_reporting_service_pb2_grpc as customers_v1_consent_record_reporting_service_pb2_grpc,
)
from acme.featureflags.v1 import feature_flag_service_pb2 as featureflags_v1_feature_flag_service_pb2
from acme.featureflags.v1 import feature_flag_service_pb2_grpc as featureflags_v1_feature_flag_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_value_calculation_service_pb2 as featurestore_v1_feature_value_calculation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_calculation_service_pb2_grpc as featurestore_v1_feature_value_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffConsentRecordReportUriRecord:
    """What hand_off_consent_record_report_uri keeps of each GenerateConsentRecordReport response."""

    download_uri: str
    report_id: str
    timezone: str


class HandOffConsentRecordReportUriTarget(Protocol):
    """Where hand_off_consent_record_report_uri hands each record."""

    async def forward(self, record: HandOffConsentRecordReportUriRecord) -> None: ...


class HandOffConsentRecordReportUriFeatureFlag:
    """Hands records to acme.featureflags.v1.FeatureFlagService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_service_pb2_grpc.FeatureFlagServiceStub(channel)

    @retry_transient
    async def forward(self, record: HandOffConsentRecordReportUriRecord) -> None:
        await self.stub.GetFeatureFlag(
            featureflags_v1_feature_flag_service_pb2.GetFeatureFlagRequest(
                feature_flag_id=record.report_id,
            ),
            timeout=10,
        )


class HandOffConsentRecordReportUriAnomalyApproval:
    """Hands records to acme.anomalies.v1.AnomalyApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_approval_service_pb2_grpc.AnomalyApprovalServiceStub(channel)

    async def forward(self, record: HandOffConsentRecordReportUriRecord) -> None:
        await self.stub.CommentAnomalyApproval(
            anomalies_v1_anomaly_approval_service_pb2.CommentAnomalyApprovalRequest(
                anomaly_id=record.report_id,
            ),
            timeout=10,
        )


class HandOffConsentRecordReportUriFeatureValueCalculation:
    """Hands records to acme.featurestore.v1.FeatureValueCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_calculation_service_pb2_grpc.FeatureValueCalculationServiceStub(
            channel,
        )

    async def forward(self, record: HandOffConsentRecordReportUriRecord) -> None:
        await self.stub.CalculateFeatureValue(
            featurestore_v1_feature_value_calculation_service_pb2.CalculateFeatureValueRequest(
                reason=record.timezone,
            ),
            timeout=10,
        )


async def hand_off_consent_record_report_uri(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.ConsentRecordReportingService/GenerateConsentRecordReport and hands what it keeps to
    the sink of its kind.
    """
    reader = customers_v1_consent_record_reporting_service_pb2_grpc.ConsentRecordReportingServiceStub(channel)
    found = await reader.GenerateConsentRecordReport(
        customers_v1_consent_record_reporting_service_pb2.GenerateConsentRecordReportRequest(consent_record_id="default-hand-off-consent-record-report-uri"),
        timeout=10,
    )
    entry = HandOffConsentRecordReportUriRecord(
        download_uri=normalize(found.download_uri),
        report_id=normalize(found.report_id),
        timezone=found.period.timezone,
    )
    sinks: dict[str, HandOffConsentRecordReportUriTarget] = {
        "feature-flag": HandOffConsentRecordReportUriFeatureFlag(channel),
        "anomaly-approval": HandOffConsentRecordReportUriAnomalyApproval(channel),
        "feature-value-calculation": HandOffConsentRecordReportUriFeatureValueCalculation(channel),
    }
    sink = sinks.get(os.environ.get("HAND_OFF_CONSENT_RECORD_REPORT_URI_TARGET", ""))
    if sink is None:
        return
    await sink.forward(entry)
