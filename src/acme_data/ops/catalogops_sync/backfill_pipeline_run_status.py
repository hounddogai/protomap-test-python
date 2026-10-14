"""Backfill pipeline run status: reads acme.pipelines.v1.PipelineRunApprovalService/RecallPipelineRun and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import (
    analytics_report_calculation_service_pb2 as analytics_v1_analytics_report_calculation_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_calculation_service_pb2_grpc as analytics_v1_analytics_report_calculation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.customers.v1 import household_approval_service_pb2 as customers_v1_household_approval_service_pb2
from acme.customers.v1 import household_approval_service_pb2_grpc as customers_v1_household_approval_service_pb2_grpc
from acme.customers.v1 import household_workflow_service_pb2 as customers_v1_household_workflow_service_pb2
from acme.customers.v1 import household_workflow_service_pb2_grpc as customers_v1_household_workflow_service_pb2_grpc
from acme.labeling.v1 import labeling_task_validation_service_pb2 as labeling_v1_labeling_task_validation_service_pb2
from acme.labeling.v1 import (
    labeling_task_validation_service_pb2_grpc as labeling_v1_labeling_task_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillPipelineRunStatusRecord:
    """What backfill_pipeline_run_status keeps of each RecallPipelineRun response."""

    status: str
    message: str
    outcome_status: str
    reference_id: str


class BackfillPipelineRunStatusSink(Protocol):
    """Where backfill_pipeline_run_status hands each record."""

    async def push(self, record: BackfillPipelineRunStatusRecord) -> None: ...


class BackfillPipelineRunStatusHouseholdWorkflow:
    """Sends records to acme.customers.v1.HouseholdWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_workflow_service_pb2_grpc.HouseholdWorkflowServiceStub(channel)

    async def push(self, record: BackfillPipelineRunStatusRecord) -> None:
        await self.stub.AdvanceHouseholdWorkflow(
            customers_v1_household_workflow_service_pb2.AdvanceHouseholdWorkflowRequest(
                household=customers_v1_customers_pb2.Household(name=record.reference_id, parent_id=record.status),
            ),
            timeout=30,
        )


class BackfillPipelineRunStatusAnalyticsReportCalculation:
    """Writes records to acme.analytics.v1.AnalyticsReportCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_calculation_service_pb2_grpc.AnalyticsReportCalculationServiceStub(
            channel,
        )

    async def push(self, record: BackfillPipelineRunStatusRecord) -> None:
        await self.stub.CalculateAnalyticsReport(
            analytics_v1_analytics_report_calculation_service_pb2.CalculateAnalyticsReportRequest(
                analytics_report=analytics_v1_analytics_pb2.AnalyticsReport(number=record.outcome_status),
            ),
            timeout=30,
        )


class BackfillPipelineRunStatusHouseholdApproval:
    """Hands records to acme.customers.v1.HouseholdApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_approval_service_pb2_grpc.HouseholdApprovalServiceStub(channel)

    async def push(self, record: BackfillPipelineRunStatusRecord) -> None:
        await self.stub.DelegateHouseholdApproval(
            customers_v1_household_approval_service_pb2.DelegateHouseholdApprovalRequest(
                household=customers_v1_customers_pb2.Household(name=record.outcome_status),
                details=customers_v1_household_approval_service_pb2.DelegateHouseholdApprovalRequest.Details(
                    approver_email=record.reference_id,
                    comment=record.message,
                ),
            ),
            timeout=30,
        )


class BackfillPipelineRunStatusLabelingTaskValidation:
    """Hands records to acme.labeling.v1.LabelingTaskValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_validation_service_pb2_grpc.LabelingTaskValidationServiceStub(channel)

    @retry_transient
    async def push(self, record: BackfillPipelineRunStatusRecord) -> None:
        await self.stub.GetLabelingTaskRules(
            labeling_v1_labeling_task_validation_service_pb2.GetLabelingTaskRulesRequest(
                labeling_task_id=record.reference_id,
            ),
            timeout=30,
        )


class BackfillPipelineRunStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: BackfillPipelineRunStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def backfill_pipeline_run_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunApprovalService/RecallPipelineRun and hands what it keeps to the sink of
    its kind.
    """
    reader = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)
    found = await reader.RecallPipelineRun(
        pipelines_v1_pipeline_run_approval_service_pb2.RecallPipelineRunRequest(reason="live-backfill-pipeline-run-status"),
        timeout=30,
    )
    record = BackfillPipelineRunStatusRecord(
        status=found.result.status,
        message=found.outcome.message,
        outcome_status=found.outcome.status,
        reference_id=normalize(found.outcome.reference_id),
    )
    await deliver_backfill_pipeline_run_status(channel, "analytics-report-calculation", record)


async def deliver_backfill_pipeline_run_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillPipelineRunStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: BackfillPipelineRunStatusSink
    match kind:
        case "household-workflow":
            sink = BackfillPipelineRunStatusHouseholdWorkflow(channel)
        case "analytics-report-calculation":
            sink = BackfillPipelineRunStatusAnalyticsReportCalculation(channel)
        case "household-approval":
            sink = BackfillPipelineRunStatusHouseholdApproval(channel)
        case "labeling-task-validation":
            sink = BackfillPipelineRunStatusLabelingTaskValidation(channel)
        case _:
            sink = BackfillPipelineRunStatusLogOnly()
    await sink.push(record)
