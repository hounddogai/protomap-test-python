"""Route analytics event source: reads acme.analytics.v1.AnalyticsEventQueryService/LookupAnalyticsEvent and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_query_service_pb2 as analytics_v1_analytics_event_query_service_pb2
from acme.analytics.v1 import (
    analytics_event_query_service_pb2_grpc as analytics_v1_analytics_event_query_service_pb2_grpc,
)
from acme.featurestore.v1 import entity_import_service_pb2 as featurestore_v1_entity_import_service_pb2
from acme.featurestore.v1 import entity_import_service_pb2_grpc as featurestore_v1_entity_import_service_pb2_grpc
from acme.featurestore.v1 import entity_validation_service_pb2 as featurestore_v1_entity_validation_service_pb2
from acme.featurestore.v1 import (
    entity_validation_service_pb2_grpc as featurestore_v1_entity_validation_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2 as modelregistry_v1_registered_model_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2_grpc as modelregistry_v1_registered_model_reporting_service_pb2_grpc,
)


@dataclass(frozen=True)
class RouteAnalyticsEventSourceRecord:
    """What route_analytics_event_source keeps of each LookupAnalyticsEvent response."""

    source: str
    status: str
    correlation_id: str


class RouteAnalyticsEventSourceTarget(Protocol):
    """Where route_analytics_event_source hands each record."""

    async def write(self, record: RouteAnalyticsEventSourceRecord) -> None: ...


class RouteAnalyticsEventSourceRegisteredModelReporting:
    """Passes records to acme.modelregistry.v1.RegisteredModelReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_reporting_service_pb2_grpc.RegisteredModelReportingServiceStub(
            channel,
        )

    async def write(self, record: RouteAnalyticsEventSourceRecord) -> None:
        await self.stub.FetchRegisteredModelReport(
            modelregistry_v1_registered_model_reporting_service_pb2.FetchRegisteredModelReportRequest(
                registered_model_id=record.source,
            ),
            timeout=15,
        )


class RouteAnalyticsEventSourceEntityImport:
    """Hands records to acme.featurestore.v1.EntityImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_import_service_pb2_grpc.EntityImportServiceStub(channel)

    async def write(self, record: RouteAnalyticsEventSourceRecord) -> None:
        await self.stub.MapEntityImportColumns(
            featurestore_v1_entity_import_service_pb2.MapEntityImportColumnsRequest(
                entity_id=record.source,
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.status),
            ),
            timeout=15,
        )


class RouteAnalyticsEventSourceEntityValidation:
    """Writes records to acme.featurestore.v1.EntityValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_validation_service_pb2_grpc.EntityValidationServiceStub(channel)

    async def write(self, record: RouteAnalyticsEventSourceRecord) -> None:
        await self.stub.ExplainEntityDecision(
            featurestore_v1_entity_validation_service_pb2.ExplainEntityDecisionRequest(
                reason=record.correlation_id,
                details=featurestore_v1_entity_validation_service_pb2.ExplainEntityDecisionRequest.Details(
                    locale=record.status,
                ),
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.source),
            ),
            timeout=15,
        )


async def route_analytics_event_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.AnalyticsEventQueryService/LookupAnalyticsEvent and hands what it keeps to the sink
    of its kind.
    """
    upstream = analytics_v1_analytics_event_query_service_pb2_grpc.AnalyticsEventQueryServiceStub(channel)
    response = await upstream.LookupAnalyticsEvent(
        analytics_v1_analytics_event_query_service_pb2.LookupAnalyticsEventRequest(analytics_event_id="current-route-analytics-event-source"),
        timeout=15,
    )
    record = RouteAnalyticsEventSourceRecord(
        source=response.analytics_event.source,
        status=response.result.status,
        correlation_id=response.analytics_event.correlation_id,
    )
    await act_on_route_analytics_event_source(channel, "entity-validation", record)


async def act_on_route_analytics_event_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteAnalyticsEventSourceRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "registered-model-reporting": lambda: RouteAnalyticsEventSourceRegisteredModelReporting(channel).write(record),
        "entity-import": lambda: RouteAnalyticsEventSourceEntityImport(channel).write(record),
        "entity-validation": lambda: RouteAnalyticsEventSourceEntityValidation(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
