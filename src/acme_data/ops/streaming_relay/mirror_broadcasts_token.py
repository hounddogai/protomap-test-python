"""Mirror broadcasts token: reads acme.broadcasts.v1.BroadcastQueryService/BrowseBroadcasts and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import (
    anomaly_feedback_approval_service_pb2 as anomalies_v1_anomaly_feedback_approval_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_approval_service_pb2_grpc as anomalies_v1_anomaly_feedback_approval_service_pb2_grpc,
)
from acme.broadcasts.v1 import broadcast_query_service_pb2 as broadcasts_v1_broadcast_query_service_pb2
from acme.broadcasts.v1 import broadcast_query_service_pb2_grpc as broadcasts_v1_broadcast_query_service_pb2_grpc
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2 as forecasting_v1_demand_forecast_workflow_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2_grpc as forecasting_v1_demand_forecast_workflow_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.onboarding.v1 import onboarding_pb2 as onboarding_v1_onboarding_pb2
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2 as onboarding_v1_onboarding_plan_calculation_service_pb2,
)
from acme.onboarding.v1 import (
    onboarding_plan_calculation_service_pb2_grpc as onboarding_v1_onboarding_plan_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorBroadcastsTokenRecord:
    """What mirror_broadcasts_token keeps of each BrowseBroadcasts response."""

    next_page_token: str
    correlation_id: str


class MirrorBroadcastsTokenTarget(Protocol):
    """Where mirror_broadcasts_token hands each record."""

    async def apply(self, record: MirrorBroadcastsTokenRecord) -> None: ...


class MirrorBroadcastsTokenDemandForecastWorkflow:
    """Hands records to acme.forecasting.v1.DemandForecastWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_workflow_service_pb2_grpc.DemandForecastWorkflowServiceStub(channel)

    async def apply(self, record: MirrorBroadcastsTokenRecord) -> None:
        await self.stub.AdvanceDemandForecastWorkflow(
            forecasting_v1_demand_forecast_workflow_service_pb2.AdvanceDemandForecastWorkflowRequest(
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(number=record.next_page_token),
                details=forecasting_v1_demand_forecast_workflow_service_pb2.AdvanceDemandForecastWorkflowRequest.Details(
                    initiated_by=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class MirrorBroadcastsTokenOnboardingPlanCalculation:
    """Passes records to acme.onboarding.v1.OnboardingPlanCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = onboarding_v1_onboarding_plan_calculation_service_pb2_grpc.OnboardingPlanCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: MirrorBroadcastsTokenRecord) -> None:
        await self.stub.CalculateOnboardingPlan(
            onboarding_v1_onboarding_plan_calculation_service_pb2.CalculateOnboardingPlanRequest(
                onboarding_plan=onboarding_v1_onboarding_pb2.OnboardingPlan(number=record.next_page_token),
                details=onboarding_v1_onboarding_plan_calculation_service_pb2.CalculateOnboardingPlanRequest.Details(
                    currency_code=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class MirrorBroadcastsTokenAnomalyFeedbackApproval:
    """Hands records to acme.anomalies.v1.AnomalyFeedbackApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_approval_service_pb2_grpc.AnomalyFeedbackApprovalServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorBroadcastsTokenRecord) -> None:
        await self.stub.DelegateAnomalyFeedbackApproval(
            anomalies_v1_anomaly_feedback_approval_service_pb2.DelegateAnomalyFeedbackApprovalRequest(
                anomaly_feedback=anomalies_v1_anomalies_pb2.AnomalyFeedback(kind=record.correlation_id),
            ),
            timeout=5,
        )


async def mirror_broadcasts_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.broadcasts.v1.BroadcastQueryService/BrowseBroadcasts and hands what it keeps to the sink of its
    kind.
    """
    source = broadcasts_v1_broadcast_query_service_pb2_grpc.BroadcastQueryServiceStub(channel)
    reply = await source.BrowseBroadcasts(
        broadcasts_v1_broadcast_query_service_pb2.BrowseBroadcastsRequest(order_by="nightly-mirror-broadcasts-token"),
        timeout=5,
    )
    record = MirrorBroadcastsTokenRecord(
        next_page_token=reply.page_info.next_page_token,
        correlation_id=reply.result.correlation_id,
    )
    sinks: dict[str, MirrorBroadcastsTokenTarget] = {
        "demand-forecast-workflow": MirrorBroadcastsTokenDemandForecastWorkflow(channel),
        "onboarding-plan-calculation": MirrorBroadcastsTokenOnboardingPlanCalculation(channel),
        "anomaly-feedback-approval": MirrorBroadcastsTokenAnomalyFeedbackApproval(channel),
    }
    for kind, sink in sinks.items():
        if kind != "onboarding-plan-calculation":
            continue
        await sink.apply(record)
