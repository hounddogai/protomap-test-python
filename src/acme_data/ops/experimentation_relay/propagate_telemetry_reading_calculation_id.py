"""Propagate telemetry reading calculation id: reads
acme.telematics.v1.TelemetryReadingCalculationService/ExplainTelemetryReadingCalculation and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2 as analytics_v1_cohort_workflow_service_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2_grpc as analytics_v1_cohort_workflow_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.forms.v1 import form_query_service_pb2 as forms_v1_form_query_service_pb2
from acme.forms.v1 import form_query_service_pb2_grpc as forms_v1_form_query_service_pb2_grpc
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2 as telematics_v1_telemetry_reading_calculation_service_pb2,
)
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2_grpc as telematics_v1_telemetry_reading_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PropagateTelemetryReadingCalculationIdRecord:
    """What propagate_telemetry_reading_calculation_id keeps of each ExplainTelemetryReadingCalculation response."""

    correlation_id: str
    kind: str
    status: str


class PropagateTelemetryReadingCalculationIdWriter(Protocol):
    """Where propagate_telemetry_reading_calculation_id hands each record."""

    async def send(self, record: PropagateTelemetryReadingCalculationIdRecord) -> None: ...


class PropagateTelemetryReadingCalculationIdCohortWorkflow:
    """Passes records to acme.analytics.v1.CohortWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_workflow_service_pb2_grpc.CohortWorkflowServiceStub(channel)

    async def send(self, record: PropagateTelemetryReadingCalculationIdRecord) -> None:
        await self.stub.ResumeCohortWorkflow(
            analytics_v1_cohort_workflow_service_pb2.ResumeCohortWorkflowRequest(
                cohort=analytics_v1_analytics_pb2.Cohort(description=record.status),
                details=analytics_v1_cohort_workflow_service_pb2.ResumeCohortWorkflowRequest.Details(
                    initiated_by=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class PropagateTelemetryReadingCalculationIdFormQuery:
    """Passes records to acme.forms.v1.FormQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forms_v1_form_query_service_pb2_grpc.FormQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: PropagateTelemetryReadingCalculationIdRecord) -> None:
        await self.stub.BrowseForms(
            forms_v1_form_query_service_pb2.BrowseFormsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.kind),
                filter=forms_v1_form_query_service_pb2.BrowseFormsRequest.Filter(query=record.status),
            ),
            timeout=5,
        )


class PropagateTelemetryReadingCalculationIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: PropagateTelemetryReadingCalculationIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def propagate_telemetry_reading_calculation_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.telematics.v1.TelemetryReadingCalculationService/ExplainTelemetryReadingCalculation and hands what
    it keeps to the sink of its kind.
    """
    reader = telematics_v1_telemetry_reading_calculation_service_pb2_grpc.TelemetryReadingCalculationServiceStub(
        channel,
    )
    found = await reader.ExplainTelemetryReadingCalculation(
        telematics_v1_telemetry_reading_calculation_service_pb2.ExplainTelemetryReadingCalculationRequest(telemetry_reading_id="default-propagate-telemetry-reading-calculation-id"),
        timeout=5,
    )
    record = PropagateTelemetryReadingCalculationIdRecord(
        correlation_id=normalize(found.telemetry_reading.correlation_id),
        kind=found.telemetry_reading.kind,
        status=found.result.status,
    )
    await dispatch_propagate_telemetry_reading_calculation_id(channel, "cohort-workflow", record)


async def dispatch_propagate_telemetry_reading_calculation_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateTelemetryReadingCalculationIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PropagateTelemetryReadingCalculationIdLogOnly().send
    if kind == "cohort-workflow":
        write = PropagateTelemetryReadingCalculationIdCohortWorkflow(channel).send
    elif kind == "form-query":
        write = PropagateTelemetryReadingCalculationIdFormQuery(channel).send
    await write(record)
