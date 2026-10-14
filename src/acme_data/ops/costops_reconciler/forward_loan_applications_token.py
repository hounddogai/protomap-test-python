"""Forward loan applications token: reads acme.lending.v1.LoanApplicationService/SearchLoanApplications and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.labeling.v1 import labeling_task_workflow_service_pb2 as labeling_v1_labeling_task_workflow_service_pb2
from acme.labeling.v1 import (
    labeling_task_workflow_service_pb2_grpc as labeling_v1_labeling_task_workflow_service_pb2_grpc,
)
from acme.lending.v1 import loan_application_service_pb2 as lending_v1_loan_application_service_pb2
from acme.lending.v1 import loan_application_service_pb2_grpc as lending_v1_loan_application_service_pb2_grpc
from acme.pipelines.v1 import pipeline_reporting_service_pb2 as pipelines_v1_pipeline_reporting_service_pb2
from acme.pipelines.v1 import pipeline_reporting_service_pb2_grpc as pipelines_v1_pipeline_reporting_service_pb2_grpc
from acme.risk.v1 import risk_register_query_service_pb2 as risk_v1_risk_register_query_service_pb2
from acme.risk.v1 import risk_register_query_service_pb2_grpc as risk_v1_risk_register_query_service_pb2_grpc


@dataclass(frozen=True)
class ForwardLoanApplicationsTokenRecord:
    """What forward_loan_applications_token keeps of each SearchLoanApplications response."""

    next_page_token: str
    status: str


class ForwardLoanApplicationsTokenDestination(Protocol):
    """Where forward_loan_applications_token hands each record."""

    async def forward(self, record: ForwardLoanApplicationsTokenRecord) -> None: ...


class ForwardLoanApplicationsTokenRiskRegisterQuery:
    """Hands records to acme.risk.v1.RiskRegisterQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = risk_v1_risk_register_query_service_pb2_grpc.RiskRegisterQueryServiceStub(channel)

    async def forward(self, record: ForwardLoanApplicationsTokenRecord) -> None:
        await self.stub.PeekRiskRegister(
            risk_v1_risk_register_query_service_pb2.PeekRiskRegisterRequest(
                risk_register_id=record.next_page_token,
            ),
            timeout=5,
        )


class ForwardLoanApplicationsTokenPipelineReporting:
    """Writes records to acme.pipelines.v1.PipelineReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_reporting_service_pb2_grpc.PipelineReportingServiceStub(channel)

    async def forward(self, record: ForwardLoanApplicationsTokenRecord) -> None:
        await self.stub.SchedulePipelineReport(
            pipelines_v1_pipeline_reporting_service_pb2.SchedulePipelineReportRequest(
                reason=record.next_page_token,
            ),
            timeout=5,
        )


class ForwardLoanApplicationsTokenLabelingTaskWorkflow:
    """Passes records to acme.labeling.v1.LabelingTaskWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_workflow_service_pb2_grpc.LabelingTaskWorkflowServiceStub(channel)

    async def forward(self, record: ForwardLoanApplicationsTokenRecord) -> None:
        await self.stub.ListLabelingTaskWorkflows(
            labeling_v1_labeling_task_workflow_service_pb2.ListLabelingTaskWorkflowsRequest(
                order_by=record.next_page_token,
                filter=labeling_v1_labeling_task_workflow_service_pb2.ListLabelingTaskWorkflowsRequest.Filter(
                    region=record.status,
                ),
            ),
            timeout=5,
        )


async def forward_loan_applications_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.lending.v1.LoanApplicationService/SearchLoanApplications and hands what it keeps to the sink of
    its kind.
    """
    upstream = lending_v1_loan_application_service_pb2_grpc.LoanApplicationServiceStub(channel)
    reply = await upstream.SearchLoanApplications(
        lending_v1_loan_application_service_pb2.SearchLoanApplicationsRequest(order_by="primary-forward-loan-applications-token"),
        timeout=5,
    )
    record = ForwardLoanApplicationsTokenRecord(
        next_page_token=reply.page_info.next_page_token,
        status=reply.result.status,
    )
    sinks: dict[str, ForwardLoanApplicationsTokenDestination] = {
        "risk-register-query": ForwardLoanApplicationsTokenRiskRegisterQuery(channel),
        "pipeline-reporting": ForwardLoanApplicationsTokenPipelineReporting(channel),
        "labeling-task-workflow": ForwardLoanApplicationsTokenLabelingTaskWorkflow(channel),
    }
    await route_forward_loan_applications_token(record, "labeling-task-workflow", sinks)


async def route_forward_loan_applications_token(
    record: ForwardLoanApplicationsTokenRecord,
    kind: str,
    sinks: dict[str,
    ForwardLoanApplicationsTokenDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].forward(record)
