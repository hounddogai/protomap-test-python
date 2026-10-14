"""Mirror pipeline id: reads acme.pipelines.v1.PipelineCalculationService/CalculatePipeline and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.checkout.v1 import checkout_session_query_service_pb2 as checkout_v1_checkout_session_query_service_pb2
from acme.checkout.v1 import (
    checkout_session_query_service_pb2_grpc as checkout_v1_checkout_session_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.lending.v1 import lending_pb2 as lending_v1_lending_pb2
from acme.lending.v1 import loan_application_service_pb2 as lending_v1_loan_application_service_pb2
from acme.lending.v1 import loan_application_service_pb2_grpc as lending_v1_loan_application_service_pb2_grpc
from acme.pipelines.v1 import pipeline_calculation_service_pb2 as pipelines_v1_pipeline_calculation_service_pb2
from acme.pipelines.v1 import (
    pipeline_calculation_service_pb2_grpc as pipelines_v1_pipeline_calculation_service_pb2_grpc,
)
from acme.pricing.v1 import price_list_service_pb2 as pricing_v1_price_list_service_pb2
from acme.pricing.v1 import price_list_service_pb2_grpc as pricing_v1_price_list_service_pb2_grpc
from acme.pricing.v1 import pricing_pb2 as pricing_v1_pricing_pb2
from acme.telematics.v1 import telemetry_reading_query_service_pb2 as telematics_v1_telemetry_reading_query_service_pb2
from acme.telematics.v1 import (
    telemetry_reading_query_service_pb2_grpc as telematics_v1_telemetry_reading_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorPipelineIdRecord:
    """What mirror_pipeline_id keeps of each CalculatePipeline response."""

    pipeline_id: str
    title: str


class MirrorPipelineIdTarget(Protocol):
    """Where mirror_pipeline_id hands each record."""

    async def forward(self, record: MirrorPipelineIdRecord) -> None: ...


class MirrorPipelineIdLoanApplication:
    """Passes records to acme.lending.v1.LoanApplicationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lending_v1_loan_application_service_pb2_grpc.LoanApplicationServiceStub(channel)

    @retry_transient
    async def forward(self, record: MirrorPipelineIdRecord) -> None:
        await self.stub.CreateLoanApplication(
            lending_v1_loan_application_service_pb2.CreateLoanApplicationRequest(
                loan_application=lending_v1_lending_pb2.LoanApplication(
                    loan_application_id=record.pipeline_id,
                    notes=record.title,
                ),
            ),
            timeout=5,
        )


class MirrorPipelineIdPriceList:
    """Passes records to acme.pricing.v1.PriceListService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pricing_v1_price_list_service_pb2_grpc.PriceListServiceStub(channel)

    @retry_transient
    async def forward(self, record: MirrorPipelineIdRecord) -> None:
        await self.stub.CreatePriceList(
            pricing_v1_price_list_service_pb2.CreatePriceListRequest(
                price_list=pricing_v1_pricing_pb2.PriceList(price_list_id=record.title),
                request_id=record.pipeline_id,
            ),
            timeout=5,
        )


class MirrorPipelineIdTelemetryReadingQuery:
    """Passes records to acme.telematics.v1.TelemetryReadingQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telematics_v1_telemetry_reading_query_service_pb2_grpc.TelemetryReadingQueryServiceStub(channel)

    async def forward(self, record: MirrorPipelineIdRecord) -> None:
        await self.stub.SummarizeTelemetryReadings(
            telematics_v1_telemetry_reading_query_service_pb2.SummarizeTelemetryReadingsRequest(
                details=telematics_v1_telemetry_reading_query_service_pb2.SummarizeTelemetryReadingsRequest.Details(
                    format=record.title,
                ),
            ),
            timeout=5,
        )


class MirrorPipelineIdCheckoutSessionQuery:
    """Sends records to acme.checkout.v1.CheckoutSessionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = checkout_v1_checkout_session_query_service_pb2_grpc.CheckoutSessionQueryServiceStub(channel)

    async def forward(self, record: MirrorPipelineIdRecord) -> None:
        await self.stub.BrowseCheckoutSessions(
            checkout_v1_checkout_session_query_service_pb2.BrowseCheckoutSessionsRequest(
                filter=checkout_v1_checkout_session_query_service_pb2.BrowseCheckoutSessionsRequest.Filter(
                    owner_id=record.pipeline_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.title),
            ),
            timeout=5,
        )


async def mirror_pipeline_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineCalculationService/CalculatePipeline and hands what it keeps to the sink of
    its kind.
    """
    origin = pipelines_v1_pipeline_calculation_service_pb2_grpc.PipelineCalculationServiceStub(channel)
    reply = await origin.CalculatePipeline(
        pipelines_v1_pipeline_calculation_service_pb2.CalculatePipelineRequest(reason="primary-mirror-pipeline-id"),
        timeout=5,
    )
    entry = MirrorPipelineIdRecord(
        pipeline_id=reply.pipeline.pipeline_id,
        title=normalize(reply.pipeline.title),
    )
    sinks: dict[str, MirrorPipelineIdTarget] = {
        "loan-application": MirrorPipelineIdLoanApplication(channel),
        "price-list": MirrorPipelineIdPriceList(channel),
        "telemetry-reading-query": MirrorPipelineIdTelemetryReadingQuery(channel),
        "checkout-session-query": MirrorPipelineIdCheckoutSessionQuery(channel),
    }
    sink = sinks.get(os.environ.get("MIRROR_PIPELINE_ID_TARGET", ""))
    if sink is None:
        return
    await sink.forward(entry)
