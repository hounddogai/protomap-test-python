"""Replay pipeline run workflow message: reads acme.pipelines.v1.PipelineRunWorkflowService/StartPipelineRunWorkflow
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.careplans.v1 import care_plan_query_service_pb2 as careplans_v1_care_plan_query_service_pb2
from acme.careplans.v1 import care_plan_query_service_pb2_grpc as careplans_v1_care_plan_query_service_pb2_grpc
from acme.ledger.v1 import ledger_account_validation_service_pb2 as ledger_v1_ledger_account_validation_service_pb2
from acme.ledger.v1 import (
    ledger_account_validation_service_pb2_grpc as ledger_v1_ledger_account_validation_service_pb2_grpc,
)
from acme.patients.v1 import patient_query_service_pb2 as patients_v1_patient_query_service_pb2
from acme.patients.v1 import patient_query_service_pb2_grpc as patients_v1_patient_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_workflow_service_pb2 as pipelines_v1_pipeline_run_workflow_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_workflow_service_pb2_grpc as pipelines_v1_pipeline_run_workflow_service_pb2_grpc,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2 as ratelimiting_v1_rate_limit_calculation_service_pb2,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2_grpc as ratelimiting_v1_rate_limit_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ReplayPipelineRunWorkflowMessageRecord:
    """What replay_pipeline_run_workflow_message keeps of each StartPipelineRunWorkflow response."""

    message: str
    reference_id: str
    correlation_id: str


class ReplayPipelineRunWorkflowMessageSink(Protocol):
    """Where replay_pipeline_run_workflow_message hands each record."""

    async def write(self, record: ReplayPipelineRunWorkflowMessageRecord) -> None: ...


class ReplayPipelineRunWorkflowMessagePatientQuery:
    """Passes records to acme.patients.v1.PatientQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_query_service_pb2_grpc.PatientQueryServiceStub(channel)

    async def write(self, record: ReplayPipelineRunWorkflowMessageRecord) -> None:
        await self.stub.CountPatients(
            patients_v1_patient_query_service_pb2.CountPatientsRequest(
                filter=patients_v1_patient_query_service_pb2.CountPatientsRequest.Filter(
                    region=record.message,
                    query=record.correlation_id,
                    owner_id=record.reference_id,
                ),
            ),
            timeout=5,
        )


class ReplayPipelineRunWorkflowMessageRateLimitCalculation:
    """Passes records to acme.ratelimiting.v1.RateLimitCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_calculation_service_pb2_grpc.RateLimitCalculationServiceStub(channel)

    async def write(self, record: ReplayPipelineRunWorkflowMessageRecord) -> None:
        await self.stub.QuoteRateLimit(
            ratelimiting_v1_rate_limit_calculation_service_pb2.QuoteRateLimitRequest(
                details=ratelimiting_v1_rate_limit_calculation_service_pb2.QuoteRateLimitRequest.Details(
                    currency_code=record.reference_id,
                ),
                reason=record.correlation_id,
            ),
            timeout=5,
        )


class ReplayPipelineRunWorkflowMessageCarePlanQuery:
    """Sends records to acme.careplans.v1.CarePlanQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_query_service_pb2_grpc.CarePlanQueryServiceStub(channel)

    async def write(self, record: ReplayPipelineRunWorkflowMessageRecord) -> None:
        await self.stub.CountCarePlans(
            careplans_v1_care_plan_query_service_pb2.CountCarePlansRequest(
                filter=careplans_v1_care_plan_query_service_pb2.CountCarePlansRequest.Filter(owner_id=record.message),
            ),
            timeout=5,
        )


class ReplayPipelineRunWorkflowMessageLedgerAccountValidation:
    """Writes records to acme.ledger.v1.LedgerAccountValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ledger_v1_ledger_account_validation_service_pb2_grpc.LedgerAccountValidationServiceStub(channel)

    async def write(self, record: ReplayPipelineRunWorkflowMessageRecord) -> None:
        await self.stub.GetLedgerAccountRules(
            ledger_v1_ledger_account_validation_service_pb2.GetLedgerAccountRulesRequest(
                ledger_account_id=record.correlation_id,
            ),
            timeout=5,
        )


async def replay_pipeline_run_workflow_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunWorkflowService/StartPipelineRunWorkflow and hands what it keeps to the
    sink of its kind.
    """
    source = pipelines_v1_pipeline_run_workflow_service_pb2_grpc.PipelineRunWorkflowServiceStub(channel)
    reply = await source.StartPipelineRunWorkflow(
        pipelines_v1_pipeline_run_workflow_service_pb2.StartPipelineRunWorkflowRequest(reason="nightly-replay-pipeline-run-workflow-message"),
        timeout=5,
    )
    item = ReplayPipelineRunWorkflowMessageRecord(
        message=reply.outcome.message,
        reference_id=normalize(reply.outcome.reference_id),
        correlation_id=reply.result.correlation_id,
    )
    await act_on_replay_pipeline_run_workflow_message(channel, "ledger-account-validation", item)


async def act_on_replay_pipeline_run_workflow_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayPipelineRunWorkflowMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "patient-query": lambda: ReplayPipelineRunWorkflowMessagePatientQuery(channel).write(record),
        "rate-limit-calculation": lambda: ReplayPipelineRunWorkflowMessageRateLimitCalculation(channel).write(record),
        "care-plan-query": lambda: ReplayPipelineRunWorkflowMessageCarePlanQuery(channel).write(record),
        "ledger-account-validation": lambda: ReplayPipelineRunWorkflowMessageLedgerAccountValidation(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
