"""Route data schema decision status: reads acme.datasets.v1.DataSchemaValidationService/ExplainDataSchemaDecision
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.certificates.v1 import (
    certificate_calculation_service_pb2 as certificates_v1_certificate_calculation_service_pb2,
)
from acme.certificates.v1 import (
    certificate_calculation_service_pb2_grpc as certificates_v1_certificate_calculation_service_pb2_grpc,
)
from acme.datasets.v1 import data_schema_validation_service_pb2 as datasets_v1_data_schema_validation_service_pb2
from acme.datasets.v1 import (
    data_schema_validation_service_pb2_grpc as datasets_v1_data_schema_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metric_alert_history_service_pb2 as metrics_v1_metric_alert_history_service_pb2
from acme.metrics.v1 import metric_alert_history_service_pb2_grpc as metrics_v1_metric_alert_history_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RouteDataSchemaDecisionStatusRecord:
    """What route_data_schema_decision_status keeps of each ExplainDataSchemaDecision response."""

    status: str
    parent_id: str
    data_schema_id: str
    correlation_id: str


class RouteDataSchemaDecisionStatusSink(Protocol):
    """Where route_data_schema_decision_status hands each record."""

    async def deliver(self, record: RouteDataSchemaDecisionStatusRecord) -> None: ...


class RouteDataSchemaDecisionStatusMetricAlertHistory:
    """Passes records to acme.metrics.v1.MetricAlertHistoryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_history_service_pb2_grpc.MetricAlertHistoryServiceStub(channel)

    async def deliver(self, record: RouteDataSchemaDecisionStatusRecord) -> None:
        await self.stub.AnnotateMetricAlertVersion(
            metrics_v1_metric_alert_history_service_pb2.AnnotateMetricAlertVersionRequest(
                metric_alert_id=record.data_schema_id,
            ),
            timeout=30,
        )


class RouteDataSchemaDecisionStatusCertificateCalculation:
    """Hands records to acme.certificates.v1.CertificateCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = certificates_v1_certificate_calculation_service_pb2_grpc.CertificateCalculationServiceStub(channel)

    async def deliver(self, record: RouteDataSchemaDecisionStatusRecord) -> None:
        await self.stub.QuoteCertificate(
            certificates_v1_certificate_calculation_service_pb2.QuoteCertificateRequest(
                details=certificates_v1_certificate_calculation_service_pb2.QuoteCertificateRequest.Details(
                    currency_code=record.data_schema_id,
                ),
                certificate_id=record.parent_id,
            ),
            timeout=30,
        )


async def route_data_schema_decision_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DataSchemaValidationService/ExplainDataSchemaDecision and hands what it keeps to the
    sink of its kind.
    """
    upstream = datasets_v1_data_schema_validation_service_pb2_grpc.DataSchemaValidationServiceStub(channel)
    response = await upstream.ExplainDataSchemaDecision(
        datasets_v1_data_schema_validation_service_pb2.ExplainDataSchemaDecisionRequest(reason="current-route-data-schema-decision-status"),
        timeout=30,
    )
    row = RouteDataSchemaDecisionStatusRecord(
        status=response.result.status,
        parent_id=normalize(response.data_schema.parent_id),
        data_schema_id=response.data_schema.data_schema_id,
        correlation_id=response.result.correlation_id,
    )
    await act_on_route_data_schema_decision_status(channel, "certificate-calculation", row)


async def act_on_route_data_schema_decision_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteDataSchemaDecisionStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "metric-alert-history": lambda: RouteDataSchemaDecisionStatusMetricAlertHistory(channel).deliver(record),
        "certificate-calculation": lambda: RouteDataSchemaDecisionStatusCertificateCalculation(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
