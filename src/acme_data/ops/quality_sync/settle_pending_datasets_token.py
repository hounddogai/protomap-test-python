"""Settle pending datasets token: reads acme.datasets.v1.DatasetApprovalService/ListPendingDatasets and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import (
    customer_segment_approval_service_pb2 as customers_v1_customer_segment_approval_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2_grpc as customers_v1_customer_segment_approval_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.datasets.v1 import dataset_approval_service_pb2 as datasets_v1_dataset_approval_service_pb2
from acme.datasets.v1 import dataset_approval_service_pb2_grpc as datasets_v1_dataset_approval_service_pb2_grpc
from acme.metrics.v1 import metric_series_export_service_pb2 as metrics_v1_metric_series_export_service_pb2
from acme.metrics.v1 import metric_series_export_service_pb2_grpc as metrics_v1_metric_series_export_service_pb2_grpc
from acme.returns.v1 import return_request_query_service_pb2 as returns_v1_return_request_query_service_pb2
from acme.returns.v1 import return_request_query_service_pb2_grpc as returns_v1_return_request_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettlePendingDatasetsTokenRecord:
    """What settle_pending_datasets_token keeps of each ListPendingDatasets response."""

    next_page_token: str
    status: str
    correlation_id: str


class SettlePendingDatasetsTokenTarget(Protocol):
    """Where settle_pending_datasets_token hands each record."""

    async def deliver(self, record: SettlePendingDatasetsTokenRecord) -> None: ...


class SettlePendingDatasetsTokenReturnRequestQuery:
    """Sends records to acme.returns.v1.ReturnRequestQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = returns_v1_return_request_query_service_pb2_grpc.ReturnRequestQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: SettlePendingDatasetsTokenRecord) -> None:
        await self.stub.SuggestReturnRequests(
            returns_v1_return_request_query_service_pb2.SuggestReturnRequestsRequest(
                order_by=record.status,
                filter=returns_v1_return_request_query_service_pb2.SuggestReturnRequestsRequest.Filter(
                    region=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class SettlePendingDatasetsTokenCustomerSegmentApproval:
    """Passes records to acme.customers.v1.CustomerSegmentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_approval_service_pb2_grpc.CustomerSegmentApprovalServiceStub(channel)

    async def deliver(self, record: SettlePendingDatasetsTokenRecord) -> None:
        await self.stub.EscalateCustomerSegment(
            customers_v1_customer_segment_approval_service_pb2.EscalateCustomerSegmentRequest(
                customer_segment=customers_v1_customers_pb2.CustomerSegment(name=record.next_page_token),
                customer_segment_id=record.correlation_id,
            ),
            timeout=30,
        )


class SettlePendingDatasetsTokenMetricSeriesExport:
    """Writes records to acme.metrics.v1.MetricSeriesExportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_export_service_pb2_grpc.MetricSeriesExportServiceStub(channel)

    async def deliver(self, record: SettlePendingDatasetsTokenRecord) -> None:
        await self.stub.GetMetricSeriesExport(
            metrics_v1_metric_series_export_service_pb2.GetMetricSeriesExportRequest(
                metric_series_id=record.status,
            ),
            timeout=30,
        )


async def settle_pending_datasets_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetApprovalService/ListPendingDatasets and hands what it keeps to the sink of its
    kind.
    """
    origin = datasets_v1_dataset_approval_service_pb2_grpc.DatasetApprovalServiceStub(channel)
    reply = await origin.ListPendingDatasets(
        datasets_v1_dataset_approval_service_pb2.ListPendingDatasetsRequest(order_by="nightly-settle-pending-datasets-token"),
        timeout=30,
    )
    entry = SettlePendingDatasetsTokenRecord(
        next_page_token=normalize(reply.page_info.next_page_token),
        status=normalize(reply.result.status),
        correlation_id=reply.result.correlation_id,
    )
    sinks: dict[str, SettlePendingDatasetsTokenTarget] = {
        "return-request-query": SettlePendingDatasetsTokenReturnRequestQuery(channel),
        "customer-segment-approval": SettlePendingDatasetsTokenCustomerSegmentApproval(channel),
        "metric-series-export": SettlePendingDatasetsTokenMetricSeriesExport(channel),
    }
    await route_settle_pending_datasets_token(entry, "customer-segment-approval", sinks)


async def route_settle_pending_datasets_token(
    record: SettlePendingDatasetsTokenRecord,
    kind: str,
    sinks: dict[str,
    SettlePendingDatasetsTokenTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.deliver(record)
