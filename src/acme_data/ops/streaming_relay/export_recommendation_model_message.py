"""Export recommendation model message: reads
acme.recommendations.v1.RecommendationModelCalculationService/SimulateRecommendationModel and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2 as anomalies_v1_anomaly_feedback_workflow_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2_grpc as anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc,
)
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2 as forecasting_v1_forecast_model_approval_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2_grpc as forecasting_v1_forecast_model_approval_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_calculation_service_pb2 as labeling_v1_label_set_calculation_service_pb2
from acme.labeling.v1 import (
    label_set_calculation_service_pb2_grpc as labeling_v1_label_set_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2 as recommendations_v1_recommendation_model_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2_grpc as recommendations_v1_recommendation_model_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportRecommendationModelMessageRecord:
    """What export_recommendation_model_message keeps of each SimulateRecommendationModel response."""

    message: str
    recommendation_model_id: str
    status: str


class ExportRecommendationModelMessageTarget(Protocol):
    """Where export_recommendation_model_message hands each record."""

    async def deliver(self, record: ExportRecommendationModelMessageRecord) -> None: ...


class ExportRecommendationModelMessageAnomalyFeedbackWorkflow:
    """Passes records to acme.anomalies.v1.AnomalyFeedbackWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc.AnomalyFeedbackWorkflowServiceStub(channel)

    async def deliver(self, record: ExportRecommendationModelMessageRecord) -> None:
        await self.stub.PauseAnomalyFeedbackWorkflow(
            anomalies_v1_anomaly_feedback_workflow_service_pb2.PauseAnomalyFeedbackWorkflowRequest(
                reason=record.recommendation_model_id,
                details=anomalies_v1_anomaly_feedback_workflow_service_pb2.PauseAnomalyFeedbackWorkflowRequest.Details(
                    initiated_by=record.message,
                    step=record.status,
                ),
            ),
            timeout=15,
        )


class ExportRecommendationModelMessageForecastModelApproval:
    """Writes records to acme.forecasting.v1.ForecastModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_approval_service_pb2_grpc.ForecastModelApprovalServiceStub(channel)

    async def deliver(self, record: ExportRecommendationModelMessageRecord) -> None:
        await self.stub.GetForecastModelApprovalStatus(
            forecasting_v1_forecast_model_approval_service_pb2.GetForecastModelApprovalStatusRequest(
                forecast_model_id=record.recommendation_model_id,
            ),
            timeout=15,
        )


class ExportRecommendationModelMessageLabelSetCalculation:
    """Hands records to acme.labeling.v1.LabelSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_calculation_service_pb2_grpc.LabelSetCalculationServiceStub(channel)

    async def deliver(self, record: ExportRecommendationModelMessageRecord) -> None:
        await self.stub.CompareLabelSetOptions(
            labeling_v1_label_set_calculation_service_pb2.CompareLabelSetOptionsRequest(
                label_set=labeling_v1_labeling_pb2.LabelSet(label_set_id=record.status),
                reason=record.recommendation_model_id,
            ),
            timeout=15,
        )


async def export_recommendation_model_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.RecommendationModelCalculationService/SimulateRecommendationModel and hands
    what it keeps to the sink of its kind.
    """
    source = recommendations_v1_recommendation_model_calculation_service_pb2_grpc.RecommendationModelCalculationServiceStub(
        channel,
    )
    found = await source.SimulateRecommendationModel(
        recommendations_v1_recommendation_model_calculation_service_pb2.SimulateRecommendationModelRequest(reason="default-export-recommendation-model-message"),
        timeout=15,
    )
    record = ExportRecommendationModelMessageRecord(
        message=found.result.message,
        recommendation_model_id=normalize(found.recommendation_model.recommendation_model_id),
        status=found.result.status,
    )
    sinks: dict[str, ExportRecommendationModelMessageTarget] = {
        "anomaly-feedback-workflow": ExportRecommendationModelMessageAnomalyFeedbackWorkflow(channel),
        "forecast-model-approval": ExportRecommendationModelMessageForecastModelApproval(channel),
        "label-set-calculation": ExportRecommendationModelMessageLabelSetCalculation(channel),
    }
    await route_export_recommendation_model_message(record, "forecast-model-approval", sinks)


async def route_export_recommendation_model_message(
    record: ExportRecommendationModelMessageRecord,
    kind: str,
    sinks: dict[str,
    ExportRecommendationModelMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].deliver(record)
