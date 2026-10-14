"""Push feature value report id: reads acme.featurestore.v1.FeatureValueReportingService/GenerateFeatureValueReport
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.documents.v1 import document_validation_service_pb2 as documents_v1_document_validation_service_pb2
from acme.documents.v1 import document_validation_service_pb2_grpc as documents_v1_document_validation_service_pb2_grpc
from acme.documents.v1 import documents_pb2 as documents_v1_documents_pb2
from acme.featurestore.v1 import (
    feature_value_reporting_service_pb2 as featurestore_v1_feature_value_reporting_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_reporting_service_pb2_grpc as featurestore_v1_feature_value_reporting_service_pb2_grpc,
)
from acme.metrics.v1 import dashboard_notification_service_pb2 as metrics_v1_dashboard_notification_service_pb2
from acme.metrics.v1 import (
    dashboard_notification_service_pb2_grpc as metrics_v1_dashboard_notification_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_import_service_pb2 as pipelines_v1_pipeline_run_import_service_pb2
from acme.pipelines.v1 import pipeline_run_import_service_pb2_grpc as pipelines_v1_pipeline_run_import_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushFeatureValueReportIdRecord:
    """What push_feature_value_report_id keeps of each GenerateFeatureValueReport response."""

    report_id: str
    correlation_id: str
    timezone: str


class PushFeatureValueReportIdDestination(Protocol):
    """Where push_feature_value_report_id hands each record."""

    async def push(self, record: PushFeatureValueReportIdRecord) -> None: ...


class PushFeatureValueReportIdDocumentValidation:
    """Writes records to acme.documents.v1.DocumentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_validation_service_pb2_grpc.DocumentValidationServiceStub(channel)

    async def push(self, record: PushFeatureValueReportIdRecord) -> None:
        await self.stub.NormalizeDocument(
            documents_v1_document_validation_service_pb2.NormalizeDocumentRequest(
                reason=record.timezone,
                document=documents_v1_documents_pb2.Document(notes=record.correlation_id),
                document_id=record.report_id,
            ),
            timeout=5,
        )


class PushFeatureValueReportIdPipelineRunImport:
    """Sends records to acme.pipelines.v1.PipelineRunImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_import_service_pb2_grpc.PipelineRunImportServiceStub(channel)

    @retry_transient
    async def push(self, record: PushFeatureValueReportIdRecord) -> None:
        await self.stub.ListPipelineRunImports(
            pipelines_v1_pipeline_run_import_service_pb2.ListPipelineRunImportsRequest(
                filter=pipelines_v1_pipeline_run_import_service_pb2.ListPipelineRunImportsRequest.Filter(
                    owner_id=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.timezone),
            ),
            timeout=5,
        )


class PushFeatureValueReportIdDashboardNotification:
    """Sends records to acme.metrics.v1.DashboardNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_notification_service_pb2_grpc.DashboardNotificationServiceStub(channel)

    async def push(self, record: PushFeatureValueReportIdRecord) -> None:
        await self.stub.SendDashboardTestNotice(
            metrics_v1_dashboard_notification_service_pb2.SendDashboardTestNoticeRequest(
                reason=record.report_id,
                details=metrics_v1_dashboard_notification_service_pb2.SendDashboardTestNoticeRequest.Details(
                    channel=record.timezone,
                ),
                dashboard_id=record.correlation_id,
            ),
            timeout=5,
        )


class PushFeatureValueReportIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: PushFeatureValueReportIdRecord) -> None:
        log.info("no sink for record %s", record.report_id)


async def push_feature_value_report_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueReportingService/GenerateFeatureValueReport and hands what it keeps to
    the sink of its kind.
    """
    upstream = featurestore_v1_feature_value_reporting_service_pb2_grpc.FeatureValueReportingServiceStub(channel)
    reply = await upstream.GenerateFeatureValueReport(
        featurestore_v1_feature_value_reporting_service_pb2.GenerateFeatureValueReportRequest(feature_value_id="default-push-feature-value-report-id"),
        timeout=5,
    )
    record = PushFeatureValueReportIdRecord(
        report_id=reply.report_id,
        correlation_id=reply.result.correlation_id,
        timezone=reply.period.timezone,
    )
    await dispatch_push_feature_value_report_id(channel, "document-validation", record)


async def dispatch_push_feature_value_report_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushFeatureValueReportIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PushFeatureValueReportIdLogOnly().push
    if kind == "document-validation":
        write = PushFeatureValueReportIdDocumentValidation(channel).push
    elif kind == "pipeline-run-import":
        write = PushFeatureValueReportIdPipelineRunImport(channel).push
    elif kind == "dashboard-notification":
        write = PushFeatureValueReportIdDashboardNotification(channel).push
    await write(record)
