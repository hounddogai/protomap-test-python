"""Mirror driver code: reads acme.drivers.v1.DriverCalculationService/CalculateDriver and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.drivers.v1 import driver_calculation_service_pb2 as drivers_v1_driver_calculation_service_pb2
from acme.drivers.v1 import driver_calculation_service_pb2_grpc as drivers_v1_driver_calculation_service_pb2_grpc
from acme.featurestore.v1 import feature_value_import_service_pb2 as featurestore_v1_feature_value_import_service_pb2
from acme.featurestore.v1 import (
    feature_value_import_service_pb2_grpc as featurestore_v1_feature_value_import_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_reporting_service_pb2 as labeling_v1_annotation_reporting_service_pb2
from acme.labeling.v1 import annotation_reporting_service_pb2_grpc as labeling_v1_annotation_reporting_service_pb2_grpc
from acme.metrics.v1 import metric_alert_query_service_pb2 as metrics_v1_metric_alert_query_service_pb2
from acme.metrics.v1 import metric_alert_query_service_pb2_grpc as metrics_v1_metric_alert_query_service_pb2_grpc
from acme.search.v1 import search_index_validation_service_pb2 as search_v1_search_index_validation_service_pb2
from acme.search.v1 import (
    search_index_validation_service_pb2_grpc as search_v1_search_index_validation_service_pb2_grpc,
)
from acme.search.v1 import search_pb2 as search_v1_search_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class MirrorDriverCodeRecord:
    """What mirror_driver_code keeps of each CalculateDriver response."""

    currency_code: str
    driver_id: str
    correlation_id: str


class MirrorDriverCodeWriter(Protocol):
    """Where mirror_driver_code hands each record."""

    async def apply(self, record: MirrorDriverCodeRecord) -> None: ...


class MirrorDriverCodeMetricAlertQuery:
    """Hands records to acme.metrics.v1.MetricAlertQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_query_service_pb2_grpc.MetricAlertQueryServiceStub(channel)

    async def apply(self, record: MirrorDriverCodeRecord) -> None:
        await self.stub.SuggestMetricAlerts(
            metrics_v1_metric_alert_query_service_pb2.SuggestMetricAlertsRequest(
                filter=metrics_v1_metric_alert_query_service_pb2.SuggestMetricAlertsRequest.Filter(
                    owner_id=record.driver_id,
                    region=record.currency_code,
                ),
            ),
            timeout=5,
        )


class MirrorDriverCodeAnnotationReporting:
    """Writes records to acme.labeling.v1.AnnotationReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_reporting_service_pb2_grpc.AnnotationReportingServiceStub(channel)

    async def apply(self, record: MirrorDriverCodeRecord) -> None:
        await self.stub.ShareAnnotationReport(
            labeling_v1_annotation_reporting_service_pb2.ShareAnnotationReportRequest(
                details=labeling_v1_annotation_reporting_service_pb2.ShareAnnotationReportRequest.Details(
                    channel=record.currency_code,
                ),
                reason=record.correlation_id,
            ),
            timeout=5,
        )


class MirrorDriverCodeFeatureValueImport:
    """Sends records to acme.featurestore.v1.FeatureValueImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_import_service_pb2_grpc.FeatureValueImportServiceStub(channel)

    async def apply(self, record: MirrorDriverCodeRecord) -> None:
        await self.stub.GetFeatureValueImportStatus(
            featurestore_v1_feature_value_import_service_pb2.GetFeatureValueImportStatusRequest(
                feature_value_id=record.correlation_id,
            ),
            timeout=5,
        )


class MirrorDriverCodeSearchIndexValidation:
    """Writes records to acme.search.v1.SearchIndexValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = search_v1_search_index_validation_service_pb2_grpc.SearchIndexValidationServiceStub(channel)

    async def apply(self, record: MirrorDriverCodeRecord) -> None:
        await self.stub.LintSearchIndexes(
            search_v1_search_index_validation_service_pb2.LintSearchIndexesRequest(
                search_index=search_v1_search_pb2.SearchIndex(name=record.driver_id),
                details=search_v1_search_index_validation_service_pb2.LintSearchIndexesRequest.Details(
                    locale=record.currency_code,
                ),
            ),
            timeout=5,
        )


async def mirror_driver_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.drivers.v1.DriverCalculationService/CalculateDriver and hands what it keeps to the sink of its
    kind.
    """
    source = drivers_v1_driver_calculation_service_pb2_grpc.DriverCalculationServiceStub(channel)
    response = await source.CalculateDriver(
        drivers_v1_driver_calculation_service_pb2.CalculateDriverRequest(driver_id="main-mirror-driver-code"),
        timeout=5,
    )
    record = MirrorDriverCodeRecord(
        currency_code=response.breakdown.currency_code,
        driver_id=normalize(response.driver.driver_id),
        correlation_id=response.result.correlation_id,
    )
    for sink in (
        MirrorDriverCodeMetricAlertQuery(channel),
        MirrorDriverCodeAnnotationReporting(channel),
        MirrorDriverCodeFeatureValueImport(channel),
        MirrorDriverCodeSearchIndexValidation(channel),
    ):
        await sink.apply(record)
