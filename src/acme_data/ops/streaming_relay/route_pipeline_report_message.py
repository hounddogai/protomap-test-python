"""Route pipeline report message: reads acme.pipelines.v1.PipelineReportingService/DeletePipelineReport and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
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
from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2 as datasets_v1_dataset_version_calculation_service_pb2,
)
from acme.datasets.v1 import (
    dataset_version_calculation_service_pb2_grpc as datasets_v1_dataset_version_calculation_service_pb2_grpc,
)
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2 as labeling_v1_annotation_workflow_service_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2_grpc as labeling_v1_annotation_workflow_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.pipelines.v1 import pipeline_reporting_service_pb2 as pipelines_v1_pipeline_reporting_service_pb2
from acme.pipelines.v1 import pipeline_reporting_service_pb2_grpc as pipelines_v1_pipeline_reporting_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_sync_service_pb2 as pipelines_v1_pipeline_run_sync_service_pb2
from acme.pipelines.v1 import pipeline_run_sync_service_pb2_grpc as pipelines_v1_pipeline_run_sync_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RoutePipelineReportMessageRecord:
    """What route_pipeline_report_message keeps of each DeletePipelineReport response."""

    message: str
    correlation_id: str
    status: str


class RoutePipelineReportMessageDestination(Protocol):
    """Where route_pipeline_report_message hands each record."""

    async def send(self, record: RoutePipelineReportMessageRecord) -> None: ...


class RoutePipelineReportMessageDatasetVersionCalculation:
    """Hands records to acme.datasets.v1.DatasetVersionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_calculation_service_pb2_grpc.DatasetVersionCalculationServiceStub(
            channel,
        )

    async def send(self, record: RoutePipelineReportMessageRecord) -> None:
        await self.stub.QuoteDatasetVersion(
            datasets_v1_dataset_version_calculation_service_pb2.QuoteDatasetVersionRequest(
                dataset_version=datasets_v1_datasets_pb2.DatasetVersion(correlation_id=record.message),
                reason=record.correlation_id,
            ),
            timeout=15,
        )


class RoutePipelineReportMessageAnnotationWorkflow:
    """Sends records to acme.labeling.v1.AnnotationWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_workflow_service_pb2_grpc.AnnotationWorkflowServiceStub(channel)

    async def send(self, record: RoutePipelineReportMessageRecord) -> None:
        await self.stub.AdvanceAnnotationWorkflow(
            labeling_v1_annotation_workflow_service_pb2.AdvanceAnnotationWorkflowRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(
                    annotation_id=record.message,
                    correlation_id=record.status,
                ),
                annotation_id=record.correlation_id,
            ),
            timeout=15,
        )


class RoutePipelineReportMessageCustomerSegmentApproval:
    """Passes records to acme.customers.v1.CustomerSegmentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_approval_service_pb2_grpc.CustomerSegmentApprovalServiceStub(channel)

    async def send(self, record: RoutePipelineReportMessageRecord) -> None:
        await self.stub.EscalateCustomerSegment(
            customers_v1_customer_segment_approval_service_pb2.EscalateCustomerSegmentRequest(
                customer_segment=customers_v1_customers_pb2.CustomerSegment(name=record.status),
            ),
            timeout=15,
        )


class RoutePipelineReportMessagePipelineRunSync:
    """Hands records to acme.pipelines.v1.PipelineRunSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_sync_service_pb2_grpc.PipelineRunSyncServiceStub(channel)

    async def send(self, record: RoutePipelineReportMessageRecord) -> None:
        await self.stub.GetPipelineRunSyncState(
            pipelines_v1_pipeline_run_sync_service_pb2.GetPipelineRunSyncStateRequest(
                pipeline_run_id=record.status,
            ),
            timeout=15,
        )


class RoutePipelineReportMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: RoutePipelineReportMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def route_pipeline_report_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineReportingService/DeletePipelineReport and hands what it keeps to the sink of
    its kind.
    """
    upstream = pipelines_v1_pipeline_reporting_service_pb2_grpc.PipelineReportingServiceStub(channel)
    found = await upstream.DeletePipelineReport(
        pipelines_v1_pipeline_reporting_service_pb2.DeletePipelineReportRequest(reason="nightly-route-pipeline-report-message"),
        timeout=15,
    )
    row = RoutePipelineReportMessageRecord(
        message=normalize(found.result.message),
        correlation_id=found.result.correlation_id,
        status=normalize(found.result.status),
    )
    await dispatch_route_pipeline_report_message(channel, "customer-segment-approval", row)


async def dispatch_route_pipeline_report_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: RoutePipelineReportMessageRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = RoutePipelineReportMessageLogOnly().send
    if kind == "dataset-version-calculation":
        write = RoutePipelineReportMessageDatasetVersionCalculation(channel).send
    elif kind == "annotation-workflow":
        write = RoutePipelineReportMessageAnnotationWorkflow(channel).send
    elif kind == "customer-segment-approval":
        write = RoutePipelineReportMessageCustomerSegmentApproval(channel).send
    elif kind == "pipeline-run-sync":
        write = RoutePipelineReportMessagePipelineRunSync(channel).send
    await write(record)
