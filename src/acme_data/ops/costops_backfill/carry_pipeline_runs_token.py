"""Carry pipeline runs token: reads acme.pipelines.v1.PipelineRunQueryService/FindPipelineRuns and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_approval_service_pb2 as customers_v1_consent_record_approval_service_pb2
from acme.customers.v1 import (
    consent_record_approval_service_pb2_grpc as customers_v1_consent_record_approval_service_pb2_grpc,
)
from acme.customers.v1 import (
    customer_segment_validation_service_pb2 as customers_v1_customer_segment_validation_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_validation_service_pb2_grpc as customers_v1_customer_segment_validation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.lineage.v1 import lineage_node_reporting_service_pb2 as lineage_v1_lineage_node_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_node_reporting_service_pb2_grpc as lineage_v1_lineage_node_reporting_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_query_service_pb2 as pipelines_v1_pipeline_run_query_service_pb2
from acme.pipelines.v1 import pipeline_run_query_service_pb2_grpc as pipelines_v1_pipeline_run_query_service_pb2_grpc
from acme.pricing.v1 import price_list_query_service_pb2 as pricing_v1_price_list_query_service_pb2
from acme.pricing.v1 import price_list_query_service_pb2_grpc as pricing_v1_price_list_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryPipelineRunsTokenRecord:
    """What carry_pipeline_runs_token keeps of each FindPipelineRuns response."""

    next_page_token: str
    status: str
    message: str
    correlation_id: str


class CarryPipelineRunsTokenDestination(Protocol):
    """Where carry_pipeline_runs_token hands each record."""

    async def send(self, record: CarryPipelineRunsTokenRecord) -> None: ...


class CarryPipelineRunsTokenPriceListQuery:
    """Sends records to acme.pricing.v1.PriceListQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pricing_v1_price_list_query_service_pb2_grpc.PriceListQueryServiceStub(channel)

    async def send(self, record: CarryPipelineRunsTokenRecord) -> None:
        await self.stub.SuggestPriceLists(
            pricing_v1_price_list_query_service_pb2.SuggestPriceListsRequest(
                filter=pricing_v1_price_list_query_service_pb2.SuggestPriceListsRequest.Filter(owner_id=record.message),
            ),
            timeout=30,
        )


class CarryPipelineRunsTokenConsentRecordApproval:
    """Sends records to acme.customers.v1.ConsentRecordApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_approval_service_pb2_grpc.ConsentRecordApprovalServiceStub(channel)

    async def send(self, record: CarryPipelineRunsTokenRecord) -> None:
        await self.stub.RejectConsentRecord(
            customers_v1_consent_record_approval_service_pb2.RejectConsentRecordRequest(
                consent_record=customers_v1_customers_pb2.ConsentRecord(consent_record_id=record.correlation_id),
                details=customers_v1_consent_record_approval_service_pb2.RejectConsentRecordRequest.Details(
                    approver_email=record.next_page_token,
                ),
            ),
            timeout=30,
        )


class CarryPipelineRunsTokenLineageNodeReporting:
    """Writes records to acme.lineage.v1.LineageNodeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_reporting_service_pb2_grpc.LineageNodeReportingServiceStub(channel)

    async def send(self, record: CarryPipelineRunsTokenRecord) -> None:
        await self.stub.FetchLineageNodeReport(
            lineage_v1_lineage_node_reporting_service_pb2.FetchLineageNodeReportRequest(
                lineage_node_id=record.status,
            ),
            timeout=30,
        )


class CarryPipelineRunsTokenCustomerSegmentValidation:
    """Passes records to acme.customers.v1.CustomerSegmentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_validation_service_pb2_grpc.CustomerSegmentValidationServiceStub(
            channel,
        )

    @retry_transient
    async def send(self, record: CarryPipelineRunsTokenRecord) -> None:
        await self.stub.LintCustomerSegments(
            customers_v1_customer_segment_validation_service_pb2.LintCustomerSegmentsRequest(
                customer_segment_id=record.next_page_token,
                reason=record.correlation_id,
            ),
            timeout=30,
        )


class CarryPipelineRunsTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: CarryPipelineRunsTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def carry_pipeline_runs_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunQueryService/FindPipelineRuns and hands what it keeps to the sink of its
    kind.
    """
    reader = pipelines_v1_pipeline_run_query_service_pb2_grpc.PipelineRunQueryServiceStub(channel)
    got = await reader.FindPipelineRuns(
        pipelines_v1_pipeline_run_query_service_pb2.FindPipelineRunsRequest(order_by="nightly-carry-pipeline-runs-token"),
        timeout=30,
    )
    row = CarryPipelineRunsTokenRecord(
        next_page_token=got.page_info.next_page_token,
        status=normalize(got.result.status),
        message=got.result.message,
        correlation_id=got.result.correlation_id,
    )
    await deliver_carry_pipeline_runs_token(channel, "consent-record-approval", row)


async def deliver_carry_pipeline_runs_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryPipelineRunsTokenRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: CarryPipelineRunsTokenDestination
    match kind:
        case "price-list-query":
            sink = CarryPipelineRunsTokenPriceListQuery(channel)
        case "consent-record-approval":
            sink = CarryPipelineRunsTokenConsentRecordApproval(channel)
        case "lineage-node-reporting":
            sink = CarryPipelineRunsTokenLineageNodeReporting(channel)
        case "customer-segment-validation":
            sink = CarryPipelineRunsTokenCustomerSegmentValidation(channel)
        case _:
            sink = CarryPipelineRunsTokenLogOnly()
    await sink.send(record)
