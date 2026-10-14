"""Export lineage edge options source: reads acme.lineage.v1.LineageEdgeCalculationService/CompareLineageEdgeOptions
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_service_pb2 as analytics_v1_analytics_event_service_pb2
from acme.analytics.v1 import analytics_event_service_pb2_grpc as analytics_v1_analytics_event_service_pb2_grpc
from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import anomaly_workflow_service_pb2 as anomalies_v1_anomaly_workflow_service_pb2
from acme.anomalies.v1 import anomaly_workflow_service_pb2_grpc as anomalies_v1_anomaly_workflow_service_pb2_grpc
from acme.labeling.v1 import annotation_workflow_service_pb2 as labeling_v1_annotation_workflow_service_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2_grpc as labeling_v1_annotation_workflow_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.lineage.v1 import lineage_edge_calculation_service_pb2 as lineage_v1_lineage_edge_calculation_service_pb2
from acme.lineage.v1 import (
    lineage_edge_calculation_service_pb2_grpc as lineage_v1_lineage_edge_calculation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_reporting_service_pb2 as modelregistry_v1_model_version_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_reporting_service_pb2_grpc as modelregistry_v1_model_version_reporting_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportLineageEdgeOptionsSourceRecord:
    """What export_lineage_edge_options_source keeps of each CompareLineageEdgeOptions response."""

    source: str
    correlation_id: str
    message: str
    result_correlation_id: str


class ExportLineageEdgeOptionsSourceTarget(Protocol):
    """Where export_lineage_edge_options_source hands each record."""

    async def forward(self, record: ExportLineageEdgeOptionsSourceRecord) -> None: ...


class ExportLineageEdgeOptionsSourceAnalyticsEvent:
    """Hands records to acme.analytics.v1.AnalyticsEventService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_event_service_pb2_grpc.AnalyticsEventServiceStub(channel)

    async def forward(self, record: ExportLineageEdgeOptionsSourceRecord) -> None:
        await self.stub.DeleteAnalyticsEvent(
            analytics_v1_analytics_event_service_pb2.DeleteAnalyticsEventRequest(
                analytics_event_id=record.source,
                etag=record.result_correlation_id,
                reason=record.message,
            ),
            timeout=10,
        )


class ExportLineageEdgeOptionsSourceModelVersionReporting:
    """Hands records to acme.modelregistry.v1.ModelVersionReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_reporting_service_pb2_grpc.ModelVersionReportingServiceStub(channel)

    async def forward(self, record: ExportLineageEdgeOptionsSourceRecord) -> None:
        await self.stub.ScheduleModelVersionReport(
            modelregistry_v1_model_version_reporting_service_pb2.ScheduleModelVersionReportRequest(
                details=modelregistry_v1_model_version_reporting_service_pb2.ScheduleModelVersionReportRequest.Details(
                    format=record.message,
                ),
            ),
            timeout=10,
        )


class ExportLineageEdgeOptionsSourceAnnotationWorkflow:
    """Writes records to acme.labeling.v1.AnnotationWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_workflow_service_pb2_grpc.AnnotationWorkflowServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportLineageEdgeOptionsSourceRecord) -> None:
        await self.stub.SignalAnnotationWorkflow(
            labeling_v1_annotation_workflow_service_pb2.SignalAnnotationWorkflowRequest(
                details=labeling_v1_annotation_workflow_service_pb2.SignalAnnotationWorkflowRequest.Details(
                    initiated_by=record.message,
                ),
                annotation=labeling_v1_labeling_pb2.Annotation(kind=record.correlation_id),
                reason=record.result_correlation_id,
            ),
            timeout=10,
        )


class ExportLineageEdgeOptionsSourceAnomalyWorkflow:
    """Sends records to acme.anomalies.v1.AnomalyWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_workflow_service_pb2_grpc.AnomalyWorkflowServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportLineageEdgeOptionsSourceRecord) -> None:
        await self.stub.AdvanceAnomalyWorkflow(
            anomalies_v1_anomaly_workflow_service_pb2.AdvanceAnomalyWorkflowRequest(
                anomaly=anomalies_v1_anomalies_pb2.Anomaly(subject=record.result_correlation_id),
                reason=record.message,
            ),
            timeout=10,
        )


class ExportLineageEdgeOptionsSourceLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: ExportLineageEdgeOptionsSourceRecord) -> None:
        log.info("no sink for record %s", record.source)


async def export_lineage_edge_options_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeCalculationService/CompareLineageEdgeOptions and hands what it keeps to the
    sink of its kind.
    """
    reader = lineage_v1_lineage_edge_calculation_service_pb2_grpc.LineageEdgeCalculationServiceStub(channel)
    found = await reader.CompareLineageEdgeOptions(
        lineage_v1_lineage_edge_calculation_service_pb2.CompareLineageEdgeOptionsRequest(lineage_edge_id="primary-export-lineage-edge-options-source"),
        timeout=10,
    )
    record = ExportLineageEdgeOptionsSourceRecord(
        source=found.lineage_edge.source,
        correlation_id=found.lineage_edge.correlation_id,
        message=normalize(found.result.message),
        result_correlation_id=found.result.correlation_id,
    )
    await deliver_export_lineage_edge_options_source(channel, "model-version-reporting", record)


async def deliver_export_lineage_edge_options_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportLineageEdgeOptionsSourceRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ExportLineageEdgeOptionsSourceTarget = ExportLineageEdgeOptionsSourceLogOnly()
    if kind == "analytics-event":
        sink = ExportLineageEdgeOptionsSourceAnalyticsEvent(channel)
    elif kind == "model-version-reporting":
        sink = ExportLineageEdgeOptionsSourceModelVersionReporting(channel)
    elif kind == "annotation-workflow":
        sink = ExportLineageEdgeOptionsSourceAnnotationWorkflow(channel)
    elif kind == "anomaly-workflow":
        sink = ExportLineageEdgeOptionsSourceAnomalyWorkflow(channel)
    await sink.forward(record)
