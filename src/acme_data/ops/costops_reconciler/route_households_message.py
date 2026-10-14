"""Route households message: reads acme.customers.v1.HouseholdQueryService/ResolveHouseholds and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import household_query_service_pb2 as customers_v1_household_query_service_pb2
from acme.customers.v1 import household_query_service_pb2_grpc as customers_v1_household_query_service_pb2_grpc
from acme.datasets.v1 import dataset_version_workflow_service_pb2 as datasets_v1_dataset_version_workflow_service_pb2
from acme.datasets.v1 import (
    dataset_version_workflow_service_pb2_grpc as datasets_v1_dataset_version_workflow_service_pb2_grpc,
)
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.fulfillment.v1 import fulfillment_query_service_pb2 as fulfillment_v1_fulfillment_query_service_pb2
from acme.fulfillment.v1 import fulfillment_query_service_pb2_grpc as fulfillment_v1_fulfillment_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_reporting_service_pb2 as pipelines_v1_pipeline_step_reporting_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_reporting_service_pb2_grpc as pipelines_v1_pipeline_step_reporting_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RouteHouseholdsMessageRecord:
    """What route_households_message keeps of each ResolveHouseholds response."""

    message: str
    next_page_token: str
    correlation_id: str


class RouteHouseholdsMessageSink(Protocol):
    """Where route_households_message hands each record."""

    async def apply(self, record: RouteHouseholdsMessageRecord) -> None: ...


class RouteHouseholdsMessagePipelineStepReporting:
    """Writes records to acme.pipelines.v1.PipelineStepReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_reporting_service_pb2_grpc.PipelineStepReportingServiceStub(channel)

    async def apply(self, record: RouteHouseholdsMessageRecord) -> None:
        await self.stub.SchedulePipelineStepReport(
            pipelines_v1_pipeline_step_reporting_service_pb2.SchedulePipelineStepReportRequest(
                details=pipelines_v1_pipeline_step_reporting_service_pb2.SchedulePipelineStepReportRequest.Details(
                    cron=record.next_page_token,
                ),
                pipeline_step_id=record.correlation_id,
            ),
            timeout=15,
        )


class RouteHouseholdsMessageFulfillmentQuery:
    """Hands records to acme.fulfillment.v1.FulfillmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fulfillment_v1_fulfillment_query_service_pb2_grpc.FulfillmentQueryServiceStub(channel)

    async def apply(self, record: RouteHouseholdsMessageRecord) -> None:
        await self.stub.PeekFulfillment(
            fulfillment_v1_fulfillment_query_service_pb2.PeekFulfillmentRequest(
                fulfillment_id=record.message,
            ),
            timeout=15,
        )


class RouteHouseholdsMessageDatasetVersionWorkflow:
    """Writes records to acme.datasets.v1.DatasetVersionWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_workflow_service_pb2_grpc.DatasetVersionWorkflowServiceStub(channel)

    async def apply(self, record: RouteHouseholdsMessageRecord) -> None:
        await self.stub.ResumeDatasetVersionWorkflow(
            datasets_v1_dataset_version_workflow_service_pb2.ResumeDatasetVersionWorkflowRequest(
                dataset_version=datasets_v1_datasets_pb2.DatasetVersion(
                    source=record.message,
                    correlation_id=record.next_page_token,
                ),
            ),
            timeout=15,
        )


async def route_households_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.HouseholdQueryService/ResolveHouseholds and hands what it keeps to the sink of its
    kind.
    """
    source = customers_v1_household_query_service_pb2_grpc.HouseholdQueryServiceStub(channel)
    got = await source.ResolveHouseholds(
        customers_v1_household_query_service_pb2.ResolveHouseholdsRequest(),
        timeout=15,
    )
    entry = RouteHouseholdsMessageRecord(
        message=got.result.message,
        next_page_token=normalize(got.page_info.next_page_token),
        correlation_id=got.result.correlation_id,
    )
    sinks: dict[str, RouteHouseholdsMessageSink] = {
        "pipeline-step-reporting": RouteHouseholdsMessagePipelineStepReporting(channel),
        "fulfillment-query": RouteHouseholdsMessageFulfillmentQuery(channel),
        "dataset-version-workflow": RouteHouseholdsMessageDatasetVersionWorkflow(channel),
    }
    for kind, sink in sinks.items():
        if kind != "dataset-version-workflow":
            continue
        await sink.apply(entry)
