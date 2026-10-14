"""Push video visit calculation id: reads
acme.telehealth.v1.VideoVisitCalculationService/ExplainVideoVisitCalculation and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_workflow_service_pb2 as analytics_v1_cohort_workflow_service_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2_grpc as analytics_v1_cohort_workflow_service_pb2_grpc
from acme.concessions.v1 import (
    concession_stand_calculation_service_pb2 as concessions_v1_concession_stand_calculation_service_pb2,
)
from acme.concessions.v1 import (
    concession_stand_calculation_service_pb2_grpc as concessions_v1_concession_stand_calculation_service_pb2_grpc,
)
from acme.concessions.v1 import concessions_pb2 as concessions_v1_concessions_pb2
from acme.telehealth.v1 import video_visit_calculation_service_pb2 as telehealth_v1_video_visit_calculation_service_pb2
from acme.telehealth.v1 import (
    video_visit_calculation_service_pb2_grpc as telehealth_v1_video_visit_calculation_service_pb2_grpc,
)
from acme.telematics.v1 import telematics_pb2 as telematics_v1_telematics_pb2
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2 as telematics_v1_telemetry_reading_calculation_service_pb2,
)
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2_grpc as telematics_v1_telemetry_reading_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushVideoVisitCalculationIdRecord:
    """What push_video_visit_calculation_id keeps of each ExplainVideoVisitCalculation response."""

    correlation_id: str
    video_visit_id: str


class PushVideoVisitCalculationIdTarget(Protocol):
    """Where push_video_visit_calculation_id hands each record."""

    async def push(self, record: PushVideoVisitCalculationIdRecord) -> None: ...


class PushVideoVisitCalculationIdConcessionStandCalculation:
    """Hands records to acme.concessions.v1.ConcessionStandCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = concessions_v1_concession_stand_calculation_service_pb2_grpc.ConcessionStandCalculationServiceStub(
            channel,
        )

    async def push(self, record: PushVideoVisitCalculationIdRecord) -> None:
        await self.stub.SimulateConcessionStand(
            concessions_v1_concession_stand_calculation_service_pb2.SimulateConcessionStandRequest(
                concession_stand=concessions_v1_concessions_pb2.ConcessionStand(code=record.video_visit_id),
            ),
            timeout=15,
        )


class PushVideoVisitCalculationIdTelemetryReadingCalculation:
    """Sends records to acme.telematics.v1.TelemetryReadingCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telematics_v1_telemetry_reading_calculation_service_pb2_grpc.TelemetryReadingCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def push(self, record: PushVideoVisitCalculationIdRecord) -> None:
        await self.stub.CompareTelemetryReadingOptions(
            telematics_v1_telemetry_reading_calculation_service_pb2.CompareTelemetryReadingOptionsRequest(
                details=telematics_v1_telemetry_reading_calculation_service_pb2.CompareTelemetryReadingOptionsRequest.Details(
                    currency_code=record.correlation_id,
                ),
                telemetry_reading=telematics_v1_telematics_pb2.TelemetryReading(
                    telemetry_reading_id=record.video_visit_id,
                ),
            ),
            timeout=15,
        )


class PushVideoVisitCalculationIdCohortWorkflow:
    """Passes records to acme.analytics.v1.CohortWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_workflow_service_pb2_grpc.CohortWorkflowServiceStub(channel)

    @retry_transient
    async def push(self, record: PushVideoVisitCalculationIdRecord) -> None:
        await self.stub.ListCohortWorkflows(
            analytics_v1_cohort_workflow_service_pb2.ListCohortWorkflowsRequest(
                order_by=record.video_visit_id,
            ),
            timeout=15,
        )


class PushVideoVisitCalculationIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: PushVideoVisitCalculationIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def push_video_visit_calculation_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.telehealth.v1.VideoVisitCalculationService/ExplainVideoVisitCalculation and hands what it keeps to
    the sink of its kind.
    """
    reader = telehealth_v1_video_visit_calculation_service_pb2_grpc.VideoVisitCalculationServiceStub(channel)
    response = await reader.ExplainVideoVisitCalculation(
        telehealth_v1_video_visit_calculation_service_pb2.ExplainVideoVisitCalculationRequest(reason="primary-push-video-visit-calculation-id"),
        timeout=15,
    )
    entry = PushVideoVisitCalculationIdRecord(
        correlation_id=response.result.correlation_id,
        video_visit_id=response.video_visit.video_visit_id,
    )
    await deliver_push_video_visit_calculation_id(channel, "concession-stand-calculation", entry)


async def deliver_push_video_visit_calculation_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushVideoVisitCalculationIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: PushVideoVisitCalculationIdTarget = PushVideoVisitCalculationIdLogOnly()
    if kind == "concession-stand-calculation":
        sink = PushVideoVisitCalculationIdConcessionStandCalculation(channel)
    elif kind == "telemetry-reading-calculation":
        sink = PushVideoVisitCalculationIdTelemetryReadingCalculation(channel)
    elif kind == "cohort-workflow":
        sink = PushVideoVisitCalculationIdCohortWorkflow(channel)
    await sink.push(record)
