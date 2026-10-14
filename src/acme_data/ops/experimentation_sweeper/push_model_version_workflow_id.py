"""Push model version workflow id: reads acme.modelregistry.v1.ModelVersionWorkflowService/RetryModelVersionWorkflow
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import customer_calculation_service_pb2 as customers_v1_customer_calculation_service_pb2
from acme.customers.v1 import (
    customer_calculation_service_pb2_grpc as customers_v1_customer_calculation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_service_pb2 as lineage_v1_lineage_node_service_pb2
from acme.lineage.v1 import lineage_node_service_pb2_grpc as lineage_v1_lineage_node_service_pb2_grpc
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2 as modelregistry_v1_model_version_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2_grpc as modelregistry_v1_model_version_workflow_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_workflow_service_pb2 as pipelines_v1_pipeline_workflow_service_pb2
from acme.pipelines.v1 import pipeline_workflow_service_pb2_grpc as pipelines_v1_pipeline_workflow_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2
from acme.telematics.v1 import telemetry_reading_query_service_pb2 as telematics_v1_telemetry_reading_query_service_pb2
from acme.telematics.v1 import (
    telemetry_reading_query_service_pb2_grpc as telematics_v1_telemetry_reading_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushModelVersionWorkflowIdRecord:
    """What push_model_version_workflow_id keeps of each RetryModelVersionWorkflow response."""

    reference_id: str
    correlation_id: str
    source: str


class PushModelVersionWorkflowIdDestination(Protocol):
    """Where push_model_version_workflow_id hands each record."""

    async def forward(self, record: PushModelVersionWorkflowIdRecord) -> None: ...


class PushModelVersionWorkflowIdCustomerCalculation:
    """Passes records to acme.customers.v1.CustomerCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_calculation_service_pb2_grpc.CustomerCalculationServiceStub(channel)

    async def forward(self, record: PushModelVersionWorkflowIdRecord) -> None:
        await self.stub.EstimateCustomer(
            customers_v1_customer_calculation_service_pb2.EstimateCustomerRequest(
                details=customers_v1_customer_calculation_service_pb2.EstimateCustomerRequest.Details(
                    currency_code=record.source,
                ),
                reason=record.reference_id,
            ),
            timeout=30,
        )


class PushModelVersionWorkflowIdPipelineWorkflow:
    """Sends records to acme.pipelines.v1.PipelineWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_workflow_service_pb2_grpc.PipelineWorkflowServiceStub(channel)

    async def forward(self, record: PushModelVersionWorkflowIdRecord) -> None:
        await self.stub.ResumePipelineWorkflow(
            pipelines_v1_pipeline_workflow_service_pb2.ResumePipelineWorkflowRequest(
                reason=record.correlation_id,
                pipeline=pipelines_v1_pipelines_pb2.Pipeline(pipeline_id=record.reference_id),
                pipeline_id=record.source,
            ),
            timeout=30,
        )


class PushModelVersionWorkflowIdTelemetryReadingQuery:
    """Sends records to acme.telematics.v1.TelemetryReadingQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telematics_v1_telemetry_reading_query_service_pb2_grpc.TelemetryReadingQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: PushModelVersionWorkflowIdRecord) -> None:
        await self.stub.BrowseTelemetryReadings(
            telematics_v1_telemetry_reading_query_service_pb2.BrowseTelemetryReadingsRequest(
                order_by=record.source,
                filter=telematics_v1_telemetry_reading_query_service_pb2.BrowseTelemetryReadingsRequest.Filter(
                    region=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.reference_id),
            ),
            timeout=30,
        )


class PushModelVersionWorkflowIdLineageNode:
    """Passes records to acme.lineage.v1.LineageNodeService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_service_pb2_grpc.LineageNodeServiceStub(channel)

    async def forward(self, record: PushModelVersionWorkflowIdRecord) -> None:
        await self.stub.DeleteLineageNode(
            lineage_v1_lineage_node_service_pb2.DeleteLineageNodeRequest(
                reason=record.source,
            ),
            timeout=30,
        )


async def push_model_version_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionWorkflowService/RetryModelVersionWorkflow and hands what it keeps to
    the sink of its kind.
    """
    upstream = modelregistry_v1_model_version_workflow_service_pb2_grpc.ModelVersionWorkflowServiceStub(channel)
    reply = await upstream.RetryModelVersionWorkflow(
        modelregistry_v1_model_version_workflow_service_pb2.RetryModelVersionWorkflowRequest(reason="default-push-model-version-workflow-id"),
        timeout=30,
    )
    row = PushModelVersionWorkflowIdRecord(
        reference_id=normalize(reply.outcome.reference_id),
        correlation_id=normalize(reply.result.correlation_id),
        source=reply.model_version.source,
    )
    sinks: dict[str, PushModelVersionWorkflowIdDestination] = {
        "customer-calculation": PushModelVersionWorkflowIdCustomerCalculation(channel),
        "pipeline-workflow": PushModelVersionWorkflowIdPipelineWorkflow(channel),
        "telemetry-reading-query": PushModelVersionWorkflowIdTelemetryReadingQuery(channel),
        "lineage-node": PushModelVersionWorkflowIdLineageNode(channel),
    }
    await route_push_model_version_workflow_id(row, "pipeline-workflow", sinks)


async def route_push_model_version_workflow_id(
    record: PushModelVersionWorkflowIdRecord,
    kind: str,
    sinks: dict[str,
    PushModelVersionWorkflowIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
