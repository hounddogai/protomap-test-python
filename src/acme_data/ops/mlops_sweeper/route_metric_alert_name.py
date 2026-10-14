"""Route metric alert name: reads acme.metrics.v1.MetricAlertAdminService/ArchiveMetricAlert and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import anomaly_validation_service_pb2 as anomalies_v1_anomaly_validation_service_pb2
from acme.anomalies.v1 import anomaly_validation_service_pb2_grpc as anomalies_v1_anomaly_validation_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import workspace_reporting_service_pb2 as datahub_v1_workspace_reporting_service_pb2
from acme.datahub.v1 import workspace_reporting_service_pb2_grpc as datahub_v1_workspace_reporting_service_pb2_grpc
from acme.featurestore.v1 import entity_validation_service_pb2 as featurestore_v1_entity_validation_service_pb2
from acme.featurestore.v1 import (
    entity_validation_service_pb2_grpc as featurestore_v1_entity_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metric_alert_admin_service_pb2 as metrics_v1_metric_alert_admin_service_pb2
from acme.metrics.v1 import metric_alert_admin_service_pb2_grpc as metrics_v1_metric_alert_admin_service_pb2_grpc
from acme.tours.v1 import tour_query_service_pb2 as tours_v1_tour_query_service_pb2
from acme.tours.v1 import tour_query_service_pb2_grpc as tours_v1_tour_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteMetricAlertNameRecord:
    """What route_metric_alert_name keeps of each ArchiveMetricAlert response."""

    name: str
    correlation_id: str


class RouteMetricAlertNameWriter(Protocol):
    """Where route_metric_alert_name hands each record."""

    async def deliver(self, record: RouteMetricAlertNameRecord) -> None: ...


class RouteMetricAlertNameEntityValidation:
    """Hands records to acme.featurestore.v1.EntityValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_validation_service_pb2_grpc.EntityValidationServiceStub(channel)

    async def deliver(self, record: RouteMetricAlertNameRecord) -> None:
        await self.stub.NormalizeEntity(
            featurestore_v1_entity_validation_service_pb2.NormalizeEntityRequest(
                details=featurestore_v1_entity_validation_service_pb2.NormalizeEntityRequest.Details(
                    locale=record.name,
                ),
            ),
            timeout=5,
        )


class RouteMetricAlertNameWorkspaceReporting:
    """Passes records to acme.datahub.v1.WorkspaceReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_reporting_service_pb2_grpc.WorkspaceReportingServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RouteMetricAlertNameRecord) -> None:
        await self.stub.ShareWorkspaceReport(
            datahub_v1_workspace_reporting_service_pb2.ShareWorkspaceReportRequest(
                workspace_id=record.correlation_id,
                details=datahub_v1_workspace_reporting_service_pb2.ShareWorkspaceReportRequest.Details(
                    channel=record.name,
                ),
            ),
            timeout=5,
        )


class RouteMetricAlertNameTourQuery:
    """Writes records to acme.tours.v1.TourQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = tours_v1_tour_query_service_pb2_grpc.TourQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RouteMetricAlertNameRecord) -> None:
        await self.stub.FindTours(
            tours_v1_tour_query_service_pb2.FindToursRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.name),
                filter=tours_v1_tour_query_service_pb2.FindToursRequest.Filter(query=record.correlation_id),
            ),
            timeout=5,
        )


class RouteMetricAlertNameAnomalyValidation:
    """Hands records to acme.anomalies.v1.AnomalyValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_validation_service_pb2_grpc.AnomalyValidationServiceStub(channel)

    async def deliver(self, record: RouteMetricAlertNameRecord) -> None:
        await self.stub.ValidateAnomaly(
            anomalies_v1_anomaly_validation_service_pb2.ValidateAnomalyRequest(
                anomaly=anomalies_v1_anomalies_pb2.Anomaly(anomaly_id=record.correlation_id),
            ),
            timeout=5,
        )


class RouteMetricAlertNameLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: RouteMetricAlertNameRecord) -> None:
        log.info("no sink for record %s", record.name)


async def route_metric_alert_name(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricAlertAdminService/ArchiveMetricAlert and hands what it keeps to the sink of its
    kind.
    """
    source = metrics_v1_metric_alert_admin_service_pb2_grpc.MetricAlertAdminServiceStub(channel)
    found = await source.ArchiveMetricAlert(
        metrics_v1_metric_alert_admin_service_pb2.ArchiveMetricAlertRequest(metric_alert_id="primary-route-metric-alert-name"),
        timeout=5,
    )
    item = RouteMetricAlertNameRecord(
        name=normalize(found.metric_alert.name),
        correlation_id=found.result.correlation_id,
    )
    await deliver_route_metric_alert_name(channel, "anomaly-validation", item)


async def deliver_route_metric_alert_name(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteMetricAlertNameRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: RouteMetricAlertNameWriter
    match kind:
        case "entity-validation":
            sink = RouteMetricAlertNameEntityValidation(channel)
        case "workspace-reporting":
            sink = RouteMetricAlertNameWorkspaceReporting(channel)
        case "tour-query":
            sink = RouteMetricAlertNameTourQuery(channel)
        case "anomaly-validation":
            sink = RouteMetricAlertNameAnomalyValidation(channel)
        case _:
            sink = RouteMetricAlertNameLogOnly()
    await sink.deliver(record)
