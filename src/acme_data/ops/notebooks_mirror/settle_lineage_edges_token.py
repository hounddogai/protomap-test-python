"""Settle lineage edges token: reads acme.lineage.v1.LineageEdgeQueryService/BrowseLineageEdges and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import (
    customer_segment_reporting_service_pb2 as customers_v1_customer_segment_reporting_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_reporting_service_pb2_grpc as customers_v1_customer_segment_reporting_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_task_query_service_pb2 as labeling_v1_labeling_task_query_service_pb2
from acme.labeling.v1 import labeling_task_query_service_pb2_grpc as labeling_v1_labeling_task_query_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_query_service_pb2 as lineage_v1_lineage_edge_query_service_pb2
from acme.lineage.v1 import lineage_edge_query_service_pb2_grpc as lineage_v1_lineage_edge_query_service_pb2_grpc
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2 as modelregistry_v1_deployment_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2_grpc as modelregistry_v1_deployment_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettleLineageEdgesTokenRecord:
    """What settle_lineage_edges_token keeps of each BrowseLineageEdges response."""

    next_page_token: str
    message: str
    correlation_id: str


class SettleLineageEdgesTokenWriter(Protocol):
    """Where settle_lineage_edges_token hands each record."""

    async def push(self, record: SettleLineageEdgesTokenRecord) -> None: ...


class SettleLineageEdgesTokenDeploymentValidation:
    """Passes records to acme.modelregistry.v1.DeploymentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_validation_service_pb2_grpc.DeploymentValidationServiceStub(channel)

    async def push(self, record: SettleLineageEdgesTokenRecord) -> None:
        await self.stub.ExplainDeploymentDecision(
            modelregistry_v1_deployment_validation_service_pb2.ExplainDeploymentDecisionRequest(
                deployment_id=record.message,
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(deployment_id=record.correlation_id),
                reason=record.next_page_token,
            ),
            timeout=30,
        )


class SettleLineageEdgesTokenCustomerSegmentReporting:
    """Hands records to acme.customers.v1.CustomerSegmentReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_reporting_service_pb2_grpc.CustomerSegmentReportingServiceStub(
            channel,
        )

    async def push(self, record: SettleLineageEdgesTokenRecord) -> None:
        await self.stub.CountCustomerSegmentTotals(
            customers_v1_customer_segment_reporting_service_pb2.CountCustomerSegmentTotalsRequest(
                filter=customers_v1_customer_segment_reporting_service_pb2.CountCustomerSegmentTotalsRequest.Filter(
                    region=record.next_page_token,
                ),
            ),
            timeout=30,
        )


class SettleLineageEdgesTokenLabelingTaskQuery:
    """Sends records to acme.labeling.v1.LabelingTaskQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_query_service_pb2_grpc.LabelingTaskQueryServiceStub(channel)

    async def push(self, record: SettleLineageEdgesTokenRecord) -> None:
        await self.stub.PeekLabelingTask(
            labeling_v1_labeling_task_query_service_pb2.PeekLabelingTaskRequest(
                labeling_task_id=record.message,
            ),
            timeout=30,
        )


class SettleLineageEdgesTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: SettleLineageEdgesTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def settle_lineage_edges_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeQueryService/BrowseLineageEdges and hands what it keeps to the sink of its
    kind.
    """
    upstream = lineage_v1_lineage_edge_query_service_pb2_grpc.LineageEdgeQueryServiceStub(channel)
    response = await upstream.BrowseLineageEdges(
        lineage_v1_lineage_edge_query_service_pb2.BrowseLineageEdgesRequest(order_by="primary-settle-lineage-edges-token"),
        timeout=30,
    )
    record = SettleLineageEdgesTokenRecord(
        next_page_token=normalize(response.page_info.next_page_token),
        message=normalize(response.result.message),
        correlation_id=response.result.correlation_id,
    )
    await deliver_settle_lineage_edges_token(channel, "customer-segment-reporting", record)


async def deliver_settle_lineage_edges_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: SettleLineageEdgesTokenRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: SettleLineageEdgesTokenWriter = SettleLineageEdgesTokenLogOnly()
    if kind == "deployment-validation":
        sink = SettleLineageEdgesTokenDeploymentValidation(channel)
    elif kind == "customer-segment-reporting":
        sink = SettleLineageEdgesTokenCustomerSegmentReporting(channel)
    elif kind == "labeling-task-query":
        sink = SettleLineageEdgesTokenLabelingTaskQuery(channel)
    await sink.push(record)
