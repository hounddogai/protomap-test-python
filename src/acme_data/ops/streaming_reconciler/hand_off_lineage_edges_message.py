"""Hand off lineage edges message: reads acme.lineage.v1.LineageEdgeQueryService/ResolveLineageEdges and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.lending.v1 import lending_pb2 as lending_v1_lending_pb2
from acme.lending.v1 import loan_application_service_pb2 as lending_v1_loan_application_service_pb2
from acme.lending.v1 import loan_application_service_pb2_grpc as lending_v1_loan_application_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_query_service_pb2 as lineage_v1_lineage_edge_query_service_pb2
from acme.lineage.v1 import lineage_edge_query_service_pb2_grpc as lineage_v1_lineage_edge_query_service_pb2_grpc
from acme.metrics.v1 import dashboard_export_service_pb2 as metrics_v1_dashboard_export_service_pb2
from acme.metrics.v1 import dashboard_export_service_pb2_grpc as metrics_v1_dashboard_export_service_pb2_grpc
from acme.payroll.v1 import pay_run_calculation_service_pb2 as payroll_v1_pay_run_calculation_service_pb2
from acme.payroll.v1 import pay_run_calculation_service_pb2_grpc as payroll_v1_pay_run_calculation_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_validation_service_pb2 as pipelines_v1_pipeline_run_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_validation_service_pb2_grpc as pipelines_v1_pipeline_run_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffLineageEdgesMessageRecord:
    """What hand_off_lineage_edges_message keeps of each ResolveLineageEdges response."""

    message: str
    correlation_id: str
    status: str
    next_page_token: str


class HandOffLineageEdgesMessageSink(Protocol):
    """Where hand_off_lineage_edges_message hands each record."""

    async def push(self, record: HandOffLineageEdgesMessageRecord) -> None: ...


class HandOffLineageEdgesMessagePayRunCalculation:
    """Hands records to acme.payroll.v1.PayRunCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = payroll_v1_pay_run_calculation_service_pb2_grpc.PayRunCalculationServiceStub(channel)

    async def push(self, record: HandOffLineageEdgesMessageRecord) -> None:
        await self.stub.GetPayRunRates(
            payroll_v1_pay_run_calculation_service_pb2.GetPayRunRatesRequest(
                pay_run_id=record.status,
            ),
            timeout=5,
        )


class HandOffLineageEdgesMessageLoanApplication:
    """Hands records to acme.lending.v1.LoanApplicationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lending_v1_loan_application_service_pb2_grpc.LoanApplicationServiceStub(channel)

    async def push(self, record: HandOffLineageEdgesMessageRecord) -> None:
        await self.stub.CloneLoanApplication(
            lending_v1_loan_application_service_pb2.CloneLoanApplicationRequest(
                request_id=record.status,
                loan_application=lending_v1_lending_pb2.LoanApplication(number=record.next_page_token),
            ),
            timeout=5,
        )


class HandOffLineageEdgesMessageDashboardExport:
    """Sends records to acme.metrics.v1.DashboardExportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_export_service_pb2_grpc.DashboardExportServiceStub(channel)

    @retry_transient
    async def push(self, record: HandOffLineageEdgesMessageRecord) -> None:
        await self.stub.ShareDashboardExport(
            metrics_v1_dashboard_export_service_pb2.ShareDashboardExportRequest(
                details=metrics_v1_dashboard_export_service_pb2.ShareDashboardExportRequest.Details(
                    channel=record.next_page_token,
                    template_id=record.status,
                ),
                dashboard_id=record.message,
            ),
            timeout=5,
        )


class HandOffLineageEdgesMessagePipelineRunValidation:
    """Hands records to acme.pipelines.v1.PipelineRunValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_validation_service_pb2_grpc.PipelineRunValidationServiceStub(channel)

    async def push(self, record: HandOffLineageEdgesMessageRecord) -> None:
        await self.stub.CheckPipelineRunEligibility(
            pipelines_v1_pipeline_run_validation_service_pb2.CheckPipelineRunEligibilityRequest(
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(
                    pipeline_run_id=record.correlation_id,
                    subject=record.status,
                ),
                details=pipelines_v1_pipeline_run_validation_service_pb2.CheckPipelineRunEligibilityRequest.Details(
                    locale=record.message,
                ),
            ),
            timeout=5,
        )


async def hand_off_lineage_edges_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeQueryService/ResolveLineageEdges and hands what it keeps to the sink of its
    kind.
    """
    origin = lineage_v1_lineage_edge_query_service_pb2_grpc.LineageEdgeQueryServiceStub(channel)
    got = await origin.ResolveLineageEdges(
        lineage_v1_lineage_edge_query_service_pb2.ResolveLineageEdgesRequest(),
        timeout=5,
    )
    entry = HandOffLineageEdgesMessageRecord(
        message=got.result.message,
        correlation_id=normalize(got.result.correlation_id),
        status=normalize(got.result.status),
        next_page_token=got.page_info.next_page_token,
    )
    sinks: dict[str, HandOffLineageEdgesMessageSink] = {
        "pay-run-calculation": HandOffLineageEdgesMessagePayRunCalculation(channel),
        "loan-application": HandOffLineageEdgesMessageLoanApplication(channel),
        "dashboard-export": HandOffLineageEdgesMessageDashboardExport(channel),
        "pipeline-run-validation": HandOffLineageEdgesMessagePipelineRunValidation(channel),
    }
    for kind, sink in sinks.items():
        if kind != "pay-run-calculation":
            continue
        await sink.push(entry)
