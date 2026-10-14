"""Export data schema calculation status: reads
acme.datasets.v1.DataSchemaCalculationService/ExplainDataSchemaCalculation and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import data_schema_calculation_service_pb2 as datasets_v1_data_schema_calculation_service_pb2
from acme.datasets.v1 import (
    data_schema_calculation_service_pb2_grpc as datasets_v1_data_schema_calculation_service_pb2_grpc,
)
from acme.dispatch.v1 import dispatch_order_query_service_pb2 as dispatch_v1_dispatch_order_query_service_pb2
from acme.dispatch.v1 import dispatch_order_query_service_pb2_grpc as dispatch_v1_dispatch_order_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_reporting_service_pb2 as pipelines_v1_pipeline_run_reporting_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_reporting_service_pb2_grpc as pipelines_v1_pipeline_run_reporting_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportDataSchemaCalculationStatusRecord:
    """What export_data_schema_calculation_status keeps of each ExplainDataSchemaCalculation response."""

    status: str
    reference_id: str
    outcome_status: str


class ExportDataSchemaCalculationStatusWriter(Protocol):
    """Where export_data_schema_calculation_status hands each record."""

    async def forward(self, record: ExportDataSchemaCalculationStatusRecord) -> None: ...


class ExportDataSchemaCalculationStatusDispatchOrderQuery:
    """Writes records to acme.dispatch.v1.DispatchOrderQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_query_service_pb2_grpc.DispatchOrderQueryServiceStub(channel)

    async def forward(self, record: ExportDataSchemaCalculationStatusRecord) -> None:
        await self.stub.BrowseDispatchOrders(
            dispatch_v1_dispatch_order_query_service_pb2.BrowseDispatchOrdersRequest(
                filter=dispatch_v1_dispatch_order_query_service_pb2.BrowseDispatchOrdersRequest.Filter(
                    query=record.reference_id,
                    owner_id=record.outcome_status,
                ),
            ),
            timeout=10,
        )


class ExportDataSchemaCalculationStatusPipelineRunReporting:
    """Passes records to acme.pipelines.v1.PipelineRunReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_reporting_service_pb2_grpc.PipelineRunReportingServiceStub(channel)

    async def forward(self, record: ExportDataSchemaCalculationStatusRecord) -> None:
        await self.stub.DeletePipelineRunReport(
            pipelines_v1_pipeline_run_reporting_service_pb2.DeletePipelineRunReportRequest(
                reason=record.status,
                pipeline_run_id=record.outcome_status,
            ),
            timeout=10,
        )


async def export_data_schema_calculation_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DataSchemaCalculationService/ExplainDataSchemaCalculation and hands what it keeps to
    the sink of its kind.
    """
    source = datasets_v1_data_schema_calculation_service_pb2_grpc.DataSchemaCalculationServiceStub(channel)
    response = await source.ExplainDataSchemaCalculation(
        datasets_v1_data_schema_calculation_service_pb2.ExplainDataSchemaCalculationRequest(reason="live-export-data-schema-calculation-status"),
        timeout=10,
    )
    record = ExportDataSchemaCalculationStatusRecord(
        status=response.result.status,
        reference_id=response.outcome.reference_id,
        outcome_status=normalize(response.outcome.status),
    )
    await act_on_export_data_schema_calculation_status(channel, "dispatch-order-query", record)


async def act_on_export_data_schema_calculation_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportDataSchemaCalculationStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "dispatch-order-query": lambda: ExportDataSchemaCalculationStatusDispatchOrderQuery(channel).forward(record),
        "pipeline-run-reporting": lambda: ExportDataSchemaCalculationStatusPipelineRunReporting(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
