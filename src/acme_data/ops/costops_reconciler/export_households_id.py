"""Export households id: reads acme.customers.v1.HouseholdCalculationService/RecalculateHouseholds and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import (
    analytics_report_approval_service_pb2 as analytics_v1_analytics_report_approval_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2_grpc as analytics_v1_analytics_report_approval_service_pb2_grpc,
)
from acme.customers.v1 import household_calculation_service_pb2 as customers_v1_household_calculation_service_pb2
from acme.customers.v1 import (
    household_calculation_service_pb2_grpc as customers_v1_household_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportHouseholdsIdRecord:
    """What export_households_id keeps of each RecalculateHouseholds response."""

    parent_id: str
    currency_code: str


class ExportHouseholdsIdWriter(Protocol):
    """Where export_households_id hands each record."""

    async def apply(self, record: ExportHouseholdsIdRecord) -> None: ...


class ExportHouseholdsIdAnalyticsReportApproval:
    """Hands records to acme.analytics.v1.AnalyticsReportApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_approval_service_pb2_grpc.AnalyticsReportApprovalServiceStub(channel)

    async def apply(self, record: ExportHouseholdsIdRecord) -> None:
        await self.stub.ListPendingAnalyticsReports(
            analytics_v1_analytics_report_approval_service_pb2.ListPendingAnalyticsReportsRequest(
                order_by=record.parent_id,
                filter=analytics_v1_analytics_report_approval_service_pb2.ListPendingAnalyticsReportsRequest.Filter(
                    owner_id=record.currency_code,
                ),
            ),
            timeout=10,
        )


class ExportHouseholdsIdPipelineRunApproval:
    """Passes records to acme.pipelines.v1.PipelineRunApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)

    async def apply(self, record: ExportHouseholdsIdRecord) -> None:
        await self.stub.ApprovePipelineRun(
            pipelines_v1_pipeline_run_approval_service_pb2.ApprovePipelineRunRequest(
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(subject=record.currency_code),
                details=pipelines_v1_pipeline_run_approval_service_pb2.ApprovePipelineRunRequest.Details(
                    approver_email=record.parent_id,
                ),
            ),
            timeout=10,
        )


async def export_households_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.HouseholdCalculationService/RecalculateHouseholds and hands what it keeps to the sink
    of its kind.
    """
    reader = customers_v1_household_calculation_service_pb2_grpc.HouseholdCalculationServiceStub(channel)
    response = await reader.RecalculateHouseholds(
        customers_v1_household_calculation_service_pb2.RecalculateHouseholdsRequest(household_id="current-export-households-id"),
        timeout=10,
    )
    row = ExportHouseholdsIdRecord(
        parent_id=response.household.parent_id,
        currency_code=normalize(response.breakdown.currency_code),
    )
    sinks: dict[str, ExportHouseholdsIdWriter] = {
        "analytics-report-approval": ExportHouseholdsIdAnalyticsReportApproval(channel),
        "pipeline-run-approval": ExportHouseholdsIdPipelineRunApproval(channel),
    }
    for kind, sink in sinks.items():
        if kind != "pipeline-run-approval":
            continue
        await sink.apply(row)
