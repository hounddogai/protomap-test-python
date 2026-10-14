"""Replay loan applications token: reads acme.lending.v1.LoanApplicationQueryService/BrowseLoanApplications and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2 as featurestore_v1_feature_view_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2_grpc as featurestore_v1_feature_view_lifecycle_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.forecasting.v1 import scenario_validation_service_pb2 as forecasting_v1_scenario_validation_service_pb2
from acme.forecasting.v1 import (
    scenario_validation_service_pb2_grpc as forecasting_v1_scenario_validation_service_pb2_grpc,
)
from acme.lending.v1 import loan_application_query_service_pb2 as lending_v1_loan_application_query_service_pb2
from acme.lending.v1 import (
    loan_application_query_service_pb2_grpc as lending_v1_loan_application_query_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_approval_service_pb2 as pipelines_v1_pipeline_approval_service_pb2
from acme.pipelines.v1 import pipeline_approval_service_pb2_grpc as pipelines_v1_pipeline_approval_service_pb2_grpc


@dataclass(frozen=True)
class ReplayLoanApplicationsTokenRecord:
    """What replay_loan_applications_token keeps of each BrowseLoanApplications response."""

    next_page_token: str
    correlation_id: str


class ReplayLoanApplicationsTokenSink(Protocol):
    """Where replay_loan_applications_token hands each record."""

    async def send(self, record: ReplayLoanApplicationsTokenRecord) -> None: ...


class ReplayLoanApplicationsTokenFeatureViewLifecycle:
    """Hands records to acme.featurestore.v1.FeatureViewLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_lifecycle_service_pb2_grpc.FeatureViewLifecycleServiceStub(channel)

    async def send(self, record: ReplayLoanApplicationsTokenRecord) -> None:
        await self.stub.ActivateFeatureView(
            featurestore_v1_feature_view_lifecycle_service_pb2.ActivateFeatureViewRequest(
                feature_view_id=record.correlation_id,
                reason=record.next_page_token,
            ),
            timeout=30,
        )


class ReplayLoanApplicationsTokenPipelineApproval:
    """Writes records to acme.pipelines.v1.PipelineApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_approval_service_pb2_grpc.PipelineApprovalServiceStub(channel)

    async def send(self, record: ReplayLoanApplicationsTokenRecord) -> None:
        await self.stub.DelegatePipelineApproval(
            pipelines_v1_pipeline_approval_service_pb2.DelegatePipelineApprovalRequest(
                reason=record.correlation_id,
            ),
            timeout=30,
        )


class ReplayLoanApplicationsTokenScenarioValidation:
    """Writes records to acme.forecasting.v1.ScenarioValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_scenario_validation_service_pb2_grpc.ScenarioValidationServiceStub(channel)

    async def send(self, record: ReplayLoanApplicationsTokenRecord) -> None:
        await self.stub.ExplainScenarioDecision(
            forecasting_v1_scenario_validation_service_pb2.ExplainScenarioDecisionRequest(
                scenario=forecasting_v1_forecasting_pb2.Scenario(scenario_id=record.correlation_id),
            ),
            timeout=30,
        )


async def replay_loan_applications_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.lending.v1.LoanApplicationQueryService/BrowseLoanApplications and hands what it keeps to the sink
    of its kind.
    """
    source = lending_v1_loan_application_query_service_pb2_grpc.LoanApplicationQueryServiceStub(channel)
    got = await source.BrowseLoanApplications(
        lending_v1_loan_application_query_service_pb2.BrowseLoanApplicationsRequest(order_by="primary-replay-loan-applications-token"),
        timeout=30,
    )
    record = ReplayLoanApplicationsTokenRecord(
        next_page_token=got.page_info.next_page_token,
        correlation_id=got.result.correlation_id,
    )
    for sink in (
        ReplayLoanApplicationsTokenFeatureViewLifecycle(channel),
        ReplayLoanApplicationsTokenPipelineApproval(channel),
        ReplayLoanApplicationsTokenScenarioValidation(channel),
    ):
        await sink.send(record)
