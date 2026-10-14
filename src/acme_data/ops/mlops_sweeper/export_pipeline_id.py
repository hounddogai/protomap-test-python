"""Export pipeline id: reads acme.pipelines.v1.PipelineLifecycleService/ActivatePipeline and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_calculation_service_pb2 as analytics_v1_cohort_calculation_service_pb2
from acme.analytics.v1 import cohort_calculation_service_pb2_grpc as analytics_v1_cohort_calculation_service_pb2_grpc
from acme.checkout.v1 import checkout_session_service_pb2 as checkout_v1_checkout_session_service_pb2
from acme.checkout.v1 import checkout_session_service_pb2_grpc as checkout_v1_checkout_session_service_pb2_grpc
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2 as pipelines_v1_pipeline_lifecycle_service_pb2
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_lifecycle_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportPipelineIdRecord:
    """What export_pipeline_id keeps of each ActivatePipeline response."""

    correlation_id: str
    pipeline_id: str
    status: str


class ExportPipelineIdSink(Protocol):
    """Where export_pipeline_id hands each record."""

    async def forward(self, record: ExportPipelineIdRecord) -> None: ...


class ExportPipelineIdCohortCalculation:
    """Sends records to acme.analytics.v1.CohortCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_calculation_service_pb2_grpc.CohortCalculationServiceStub(channel)

    async def forward(self, record: ExportPipelineIdRecord) -> None:
        await self.stub.SimulateCohort(
            analytics_v1_cohort_calculation_service_pb2.SimulateCohortRequest(
                reason=record.status,
                cohort=analytics_v1_analytics_pb2.Cohort(description=record.pipeline_id),
            ),
            timeout=30,
        )


class ExportPipelineIdCheckoutSession:
    """Hands records to acme.checkout.v1.CheckoutSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = checkout_v1_checkout_session_service_pb2_grpc.CheckoutSessionServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportPipelineIdRecord) -> None:
        await self.stub.CreateCheckoutSession(
            checkout_v1_checkout_session_service_pb2.CreateCheckoutSessionRequest(
                request_id=record.correlation_id,
            ),
            timeout=30,
        )


class ExportPipelineIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: ExportPipelineIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def export_pipeline_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineLifecycleService/ActivatePipeline and hands what it keeps to the sink of its
    kind.
    """
    origin = pipelines_v1_pipeline_lifecycle_service_pb2_grpc.PipelineLifecycleServiceStub(channel)
    reply = await origin.ActivatePipeline(
        pipelines_v1_pipeline_lifecycle_service_pb2.ActivatePipelineRequest(reason="main-export-pipeline-id"),
        timeout=30,
    )
    record = ExportPipelineIdRecord(
        correlation_id=reply.result.correlation_id,
        pipeline_id=normalize(reply.pipeline.pipeline_id),
        status=normalize(reply.result.status),
    )
    await deliver_export_pipeline_id(channel, "checkout-session", record)


async def deliver_export_pipeline_id(channel: grpc.aio.Channel, kind: str, record: ExportPipelineIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: ExportPipelineIdSink = ExportPipelineIdLogOnly()
    if kind == "cohort-calculation":
        sink = ExportPipelineIdCohortCalculation(channel)
    elif kind == "checkout-session":
        sink = ExportPipelineIdCheckoutSession(channel)
    await sink.forward(record)
