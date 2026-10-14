"""Hand off lineage edge report status: reads acme.lineage.v1.LineageEdgeReportingService/DeleteLineageEdgeReport
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.assets.v1 import fixed_asset_service_pb2 as assets_v1_fixed_asset_service_pb2
from acme.assets.v1 import fixed_asset_service_pb2_grpc as assets_v1_fixed_asset_service_pb2_grpc
from acme.datasets.v1 import dataset_workflow_service_pb2 as datasets_v1_dataset_workflow_service_pb2
from acme.datasets.v1 import dataset_workflow_service_pb2_grpc as datasets_v1_dataset_workflow_service_pb2_grpc
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.identity.v1 import user_query_service_pb2 as identity_v1_user_query_service_pb2
from acme.identity.v1 import user_query_service_pb2_grpc as identity_v1_user_query_service_pb2_grpc
from acme.lineage.v1 import impact_calculation_service_pb2 as lineage_v1_impact_calculation_service_pb2
from acme.lineage.v1 import impact_calculation_service_pb2_grpc as lineage_v1_impact_calculation_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_reporting_service_pb2 as lineage_v1_lineage_edge_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_edge_reporting_service_pb2_grpc as lineage_v1_lineage_edge_reporting_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HandOffLineageEdgeReportStatusRecord:
    """What hand_off_lineage_edge_report_status keeps of each DeleteLineageEdgeReport response."""

    status: str
    message: str
    correlation_id: str


class HandOffLineageEdgeReportStatusTarget(Protocol):
    """Where hand_off_lineage_edge_report_status hands each record."""

    async def send(self, record: HandOffLineageEdgeReportStatusRecord) -> None: ...


class HandOffLineageEdgeReportStatusFixedAsset:
    """Sends records to acme.assets.v1.FixedAssetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = assets_v1_fixed_asset_service_pb2_grpc.FixedAssetServiceStub(channel)

    async def send(self, record: HandOffLineageEdgeReportStatusRecord) -> None:
        await self.stub.CreateFixedAsset(
            assets_v1_fixed_asset_service_pb2.CreateFixedAssetRequest(
                request_id=record.correlation_id,
            ),
            timeout=5,
        )


class HandOffLineageEdgeReportStatusImpactCalculation:
    """Hands records to acme.lineage.v1.ImpactCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_calculation_service_pb2_grpc.ImpactCalculationServiceStub(channel)

    async def send(self, record: HandOffLineageEdgeReportStatusRecord) -> None:
        await self.stub.CalculateImpact(
            lineage_v1_impact_calculation_service_pb2.CalculateImpactRequest(
                impact=lineage_v1_lineage_pb2.Impact(subject=record.status),
                impact_id=record.message,
            ),
            timeout=5,
        )


class HandOffLineageEdgeReportStatusUserQuery:
    """Sends records to acme.identity.v1.UserQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = identity_v1_user_query_service_pb2_grpc.UserQueryServiceStub(channel)

    async def send(self, record: HandOffLineageEdgeReportStatusRecord) -> None:
        await self.stub.FindUsers(
            identity_v1_user_query_service_pb2.FindUsersRequest(
                filter=identity_v1_user_query_service_pb2.FindUsersRequest.Filter(
                    query=record.correlation_id,
                    region=record.message,
                ),
                order_by=record.status,
            ),
            timeout=5,
        )


class HandOffLineageEdgeReportStatusDatasetWorkflow:
    """Writes records to acme.datasets.v1.DatasetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_workflow_service_pb2_grpc.DatasetWorkflowServiceStub(channel)

    async def send(self, record: HandOffLineageEdgeReportStatusRecord) -> None:
        await self.stub.StartDatasetWorkflow(
            datasets_v1_dataset_workflow_service_pb2.StartDatasetWorkflowRequest(
                dataset=datasets_v1_datasets_pb2.Dataset(dataset_id=record.correlation_id),
                details=datasets_v1_dataset_workflow_service_pb2.StartDatasetWorkflowRequest.Details(
                    step=record.message,
                ),
            ),
            timeout=5,
        )


class HandOffLineageEdgeReportStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: HandOffLineageEdgeReportStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def hand_off_lineage_edge_report_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeReportingService/DeleteLineageEdgeReport and hands what it keeps to the sink
    of its kind.
    """
    upstream = lineage_v1_lineage_edge_reporting_service_pb2_grpc.LineageEdgeReportingServiceStub(channel)
    found = await upstream.DeleteLineageEdgeReport(
        lineage_v1_lineage_edge_reporting_service_pb2.DeleteLineageEdgeReportRequest(lineage_edge_id="default-hand-off-lineage-edge-report-status"),
        timeout=5,
    )
    entry = HandOffLineageEdgeReportStatusRecord(
        status=normalize(found.result.status),
        message=normalize(found.result.message),
        correlation_id=found.result.correlation_id,
    )
    await dispatch_hand_off_lineage_edge_report_status(channel, "user-query", entry)


async def dispatch_hand_off_lineage_edge_report_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffLineageEdgeReportStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = HandOffLineageEdgeReportStatusLogOnly().send
    if kind == "fixed-asset":
        write = HandOffLineageEdgeReportStatusFixedAsset(channel).send
    elif kind == "impact-calculation":
        write = HandOffLineageEdgeReportStatusImpactCalculation(channel).send
    elif kind == "user-query":
        write = HandOffLineageEdgeReportStatusUserQuery(channel).send
    elif kind == "dataset-workflow":
        write = HandOffLineageEdgeReportStatusDatasetWorkflow(channel).send
    await write(record)
