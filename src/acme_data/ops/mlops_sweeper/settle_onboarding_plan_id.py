"""Settle onboarding plan id: reads acme.onboarding.v1.OnboardingPlanCalculationService/SimulateOnboardingPlan and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2 as anomalies_v1_anomaly_feedback_workflow_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2_grpc as anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc,
)
from acme.featurestore.v1 import entity_approval_service_pb2 as featurestore_v1_entity_approval_service_pb2
from acme.featurestore.v1 import entity_approval_service_pb2_grpc as featurestore_v1_entity_approval_service_pb2_grpc
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2 as onboarding_v1_onboarding_plan_calculation_service_pb2,
)
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2_grpc as onboarding_v1_onboarding_plan_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettleOnboardingPlanIdRecord:
    """What settle_onboarding_plan_id keeps of each SimulateOnboardingPlan response."""

    correlation_id: str
    currency_code: str


class SettleOnboardingPlanIdSink(Protocol):
    """Where settle_onboarding_plan_id hands each record."""

    async def send(self, record: SettleOnboardingPlanIdRecord) -> None: ...


class SettleOnboardingPlanIdEntityApproval:
    """Passes records to acme.featurestore.v1.EntityApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_approval_service_pb2_grpc.EntityApprovalServiceStub(channel)

    @retry_transient
    async def send(self, record: SettleOnboardingPlanIdRecord) -> None:
        await self.stub.SubmitEntity(
            featurestore_v1_entity_approval_service_pb2.SubmitEntityRequest(
                details=featurestore_v1_entity_approval_service_pb2.SubmitEntityRequest.Details(
                    comment=record.currency_code,
                ),
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.correlation_id),
            ),
            timeout=10,
        )


class SettleOnboardingPlanIdAnomalyFeedbackWorkflow:
    """Passes records to acme.anomalies.v1.AnomalyFeedbackWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc.AnomalyFeedbackWorkflowServiceStub(channel)

    @retry_transient
    async def send(self, record: SettleOnboardingPlanIdRecord) -> None:
        await self.stub.CancelAnomalyFeedbackWorkflow(
            anomalies_v1_anomaly_feedback_workflow_service_pb2.CancelAnomalyFeedbackWorkflowRequest(
                reason=record.correlation_id,
                anomaly_feedback=anomalies_v1_anomalies_pb2.AnomalyFeedback(correlation_id=record.currency_code),
            ),
            timeout=10,
        )


async def settle_onboarding_plan_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.onboarding.v1.OnboardingPlanCalculationService/SimulateOnboardingPlan and hands what it keeps to
    the sink of its kind.
    """
    origin = onboarding_v1_onboarding_plan_calculation_service_pb2_grpc.OnboardingPlanCalculationServiceStub(channel)
    reply = await origin.SimulateOnboardingPlan(
        onboarding_v1_onboarding_plan_calculation_service_pb2.SimulateOnboardingPlanRequest(reason="nightly-settle-onboarding-plan-id"),
        timeout=10,
    )
    record = SettleOnboardingPlanIdRecord(
        correlation_id=reply.result.correlation_id,
        currency_code=reply.breakdown.currency_code,
    )
    sinks: list[SettleOnboardingPlanIdSink] = [
        SettleOnboardingPlanIdEntityApproval(channel),
        SettleOnboardingPlanIdAnomalyFeedbackWorkflow(channel),
    ]
    await sinks[0].send(record)
