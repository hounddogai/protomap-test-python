"""Export forecast model workflow id: reads
acme.forecasting.v1.ForecastModelWorkflowService/StartForecastModelWorkflow and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.compliance.v1 import (
    compliance_case_calculation_service_pb2 as compliance_v1_compliance_case_calculation_service_pb2,
)
from acme.compliance.v1 import (
    compliance_case_calculation_service_pb2_grpc as compliance_v1_compliance_case_calculation_service_pb2_grpc,
)
from acme.compliance.v1 import compliance_pb2 as compliance_v1_compliance_pb2
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.customers.v1 import preference_validation_service_pb2 as customers_v1_preference_validation_service_pb2
from acme.customers.v1 import (
    preference_validation_service_pb2_grpc as customers_v1_preference_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import (
    forecast_model_workflow_service_pb2 as forecasting_v1_forecast_model_workflow_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_workflow_service_pb2_grpc as forecasting_v1_forecast_model_workflow_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_approval_service_pb2 as labeling_v1_label_set_approval_service_pb2
from acme.labeling.v1 import label_set_approval_service_pb2_grpc as labeling_v1_label_set_approval_service_pb2_grpc


@dataclass(frozen=True)
class ExportForecastModelWorkflowIdRecord:
    """What export_forecast_model_workflow_id keeps of each StartForecastModelWorkflow response."""

    correlation_id: str
    name: str


class ExportForecastModelWorkflowIdTarget(Protocol):
    """Where export_forecast_model_workflow_id hands each record."""

    async def deliver(self, record: ExportForecastModelWorkflowIdRecord) -> None: ...


class ExportForecastModelWorkflowIdComplianceCaseCalculation:
    """Writes records to acme.compliance.v1.ComplianceCaseCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = compliance_v1_compliance_case_calculation_service_pb2_grpc.ComplianceCaseCalculationServiceStub(
            channel,
        )

    async def deliver(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        await self.stub.CompareComplianceCaseOptions(
            compliance_v1_compliance_case_calculation_service_pb2.CompareComplianceCaseOptionsRequest(
                compliance_case=compliance_v1_compliance_pb2.ComplianceCase(subject=record.correlation_id),
                compliance_case_id=record.name,
            ),
            timeout=30,
        )


class ExportForecastModelWorkflowIdPreferenceValidation:
    """Hands records to acme.customers.v1.PreferenceValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_validation_service_pb2_grpc.PreferenceValidationServiceStub(channel)

    async def deliver(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        await self.stub.ExplainPreferenceDecision(
            customers_v1_preference_validation_service_pb2.ExplainPreferenceDecisionRequest(
                details=customers_v1_preference_validation_service_pb2.ExplainPreferenceDecisionRequest.Details(
                    locale=record.correlation_id,
                ),
                preference=customers_v1_customers_pb2.Preference(preference_id=record.name),
            ),
            timeout=30,
        )


class ExportForecastModelWorkflowIdLabelSetApproval:
    """Hands records to acme.labeling.v1.LabelSetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_approval_service_pb2_grpc.LabelSetApprovalServiceStub(channel)

    async def deliver(self, record: ExportForecastModelWorkflowIdRecord) -> None:
        await self.stub.CommentLabelSetApproval(
            labeling_v1_label_set_approval_service_pb2.CommentLabelSetApprovalRequest(
                label_set_id=record.correlation_id,
                details=labeling_v1_label_set_approval_service_pb2.CommentLabelSetApprovalRequest.Details(
                    approver_email=record.name,
                ),
            ),
            timeout=30,
        )


async def export_forecast_model_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ForecastModelWorkflowService/StartForecastModelWorkflow and hands what it keeps to
    the sink of its kind.
    """
    upstream = forecasting_v1_forecast_model_workflow_service_pb2_grpc.ForecastModelWorkflowServiceStub(channel)
    found = await upstream.StartForecastModelWorkflow(
        forecasting_v1_forecast_model_workflow_service_pb2.StartForecastModelWorkflowRequest(reason="current-export-forecast-model-workflow-id"),
        timeout=30,
    )
    record = ExportForecastModelWorkflowIdRecord(
        correlation_id=found.result.correlation_id,
        name=found.forecast_model.name,
    )
    for sink in (
        ExportForecastModelWorkflowIdComplianceCaseCalculation(channel),
        ExportForecastModelWorkflowIdPreferenceValidation(channel),
        ExportForecastModelWorkflowIdLabelSetApproval(channel),
    ):
        await sink.deliver(record)
