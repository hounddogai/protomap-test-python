"""Propagate anomalies message: reads acme.anomalies.v1.AnomalyQueryService/ResolveAnomalies and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomaly_query_service_pb2 as anomalies_v1_anomaly_query_service_pb2
from acme.anomalies.v1 import anomaly_query_service_pb2_grpc as anomalies_v1_anomaly_query_service_pb2_grpc
from acme.customers.v1 import (
    customer_segment_reporting_service_pb2 as customers_v1_customer_segment_reporting_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_reporting_service_pb2_grpc as customers_v1_customer_segment_reporting_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    recommendation_set_validation_service_pb2 as recommendations_v1_recommendation_set_validation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_validation_service_pb2_grpc as recommendations_v1_recommendation_set_validation_service_pb2_grpc,
)


@dataclass(frozen=True)
class PropagateAnomaliesMessageRecord:
    """What propagate_anomalies_message keeps of each ResolveAnomalies response."""

    message: str
    next_page_token: str
    status: str
    correlation_id: str


class PropagateAnomaliesMessageDestination(Protocol):
    """Where propagate_anomalies_message hands each record."""

    async def deliver(self, record: PropagateAnomaliesMessageRecord) -> None: ...


class PropagateAnomaliesMessageCustomerSegmentReporting:
    """Writes records to acme.customers.v1.CustomerSegmentReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_reporting_service_pb2_grpc.CustomerSegmentReportingServiceStub(
            channel,
        )

    async def deliver(self, record: PropagateAnomaliesMessageRecord) -> None:
        await self.stub.ScheduleCustomerSegmentReport(
            customers_v1_customer_segment_reporting_service_pb2.ScheduleCustomerSegmentReportRequest(
                details=customers_v1_customer_segment_reporting_service_pb2.ScheduleCustomerSegmentReportRequest.Details(
                    format=record.status,
                ),
            ),
            timeout=5,
        )


class PropagateAnomaliesMessageRecommendationSetValidation:
    """Passes records to acme.recommendations.v1.RecommendationSetValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_validation_service_pb2_grpc.RecommendationSetValidationServiceStub(
            channel,
        )

    async def deliver(self, record: PropagateAnomaliesMessageRecord) -> None:
        await self.stub.GetRecommendationSetRules(
            recommendations_v1_recommendation_set_validation_service_pb2.GetRecommendationSetRulesRequest(
                recommendation_set_id=record.message,
            ),
            timeout=5,
        )


async def propagate_anomalies_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.AnomalyQueryService/ResolveAnomalies and hands what it keeps to the sink of its kind."""
    reader = anomalies_v1_anomaly_query_service_pb2_grpc.AnomalyQueryServiceStub(channel)
    response = await reader.ResolveAnomalies(
        anomalies_v1_anomaly_query_service_pb2.ResolveAnomaliesRequest(),
        timeout=5,
    )
    record = PropagateAnomaliesMessageRecord(
        message=response.result.message,
        next_page_token=response.page_info.next_page_token,
        status=response.result.status,
        correlation_id=response.result.correlation_id,
    )
    sinks: dict[str, PropagateAnomaliesMessageDestination] = {
        "customer-segment-reporting": PropagateAnomaliesMessageCustomerSegmentReporting(channel),
        "recommendation-set-validation": PropagateAnomaliesMessageRecommendationSetValidation(channel),
    }
    for kind, sink in sinks.items():
        if kind != "recommendation-set-validation":
            continue
        await sink.deliver(record)
