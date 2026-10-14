"""Propagate pending forecast models message: reads
acme.forecasting.v1.ForecastModelApprovalService/ListPendingForecastModels and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2 as forecasting_v1_forecast_model_approval_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_approval_service_pb2_grpc as forecasting_v1_forecast_model_approval_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_validation_service_pb2 as labeling_v1_label_set_validation_service_pb2
from acme.labeling.v1 import label_set_validation_service_pb2_grpc as labeling_v1_label_set_validation_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.lineage.v1 import impact_import_service_pb2 as lineage_v1_impact_import_service_pb2
from acme.lineage.v1 import impact_import_service_pb2_grpc as lineage_v1_impact_import_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2 as recommendations_v1_recommendation_set_workflow_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_workflow_service_pb2_grpc as recommendations_v1_recommendation_set_workflow_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagatePendingForecastModelsMessageRecord:
    """What propagate_pending_forecast_models_message keeps of each ListPendingForecastModels response."""

    message: str
    status: str


class PropagatePendingForecastModelsMessageWriter(Protocol):
    """Where propagate_pending_forecast_models_message hands each record."""

    async def apply(self, record: PropagatePendingForecastModelsMessageRecord) -> None: ...


class PropagatePendingForecastModelsMessageLabelSetValidation:
    """Hands records to acme.labeling.v1.LabelSetValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_validation_service_pb2_grpc.LabelSetValidationServiceStub(channel)

    @retry_transient
    async def apply(self, record: PropagatePendingForecastModelsMessageRecord) -> None:
        await self.stub.PreviewLabelSet(
            labeling_v1_label_set_validation_service_pb2.PreviewLabelSetRequest(
                reason=record.status,
                label_set=labeling_v1_labeling_pb2.LabelSet(name=record.message),
            ),
            timeout=5,
        )


class PropagatePendingForecastModelsMessageImpactImport:
    """Hands records to acme.lineage.v1.ImpactImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_import_service_pb2_grpc.ImpactImportServiceStub(channel)

    @retry_transient
    async def apply(self, record: PropagatePendingForecastModelsMessageRecord) -> None:
        await self.stub.GetImpactImportStatus(
            lineage_v1_impact_import_service_pb2.GetImpactImportStatusRequest(
                impact_id=record.status,
            ),
            timeout=5,
        )


class PropagatePendingForecastModelsMessageRecommendationSetWorkflow:
    """Writes records to acme.recommendations.v1.RecommendationSetWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_workflow_service_pb2_grpc.RecommendationSetWorkflowServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: PropagatePendingForecastModelsMessageRecord) -> None:
        await self.stub.SignalRecommendationSetWorkflow(
            recommendations_v1_recommendation_set_workflow_service_pb2.SignalRecommendationSetWorkflowRequest(
                recommendation_set=recommendations_v1_recommendations_pb2.RecommendationSet(
                    notes=record.message,
                    number=record.status,
                ),
            ),
            timeout=5,
        )


async def propagate_pending_forecast_models_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ForecastModelApprovalService/ListPendingForecastModels and hands what it keeps to
    the sink of its kind.
    """
    source = forecasting_v1_forecast_model_approval_service_pb2_grpc.ForecastModelApprovalServiceStub(channel)
    response = await source.ListPendingForecastModels(
        forecasting_v1_forecast_model_approval_service_pb2.ListPendingForecastModelsRequest(order_by="live-propagate-pending-forecast-models-message"),
        timeout=5,
    )
    row = PropagatePendingForecastModelsMessageRecord(
        message=response.result.message,
        status=normalize(response.result.status),
    )
    sinks: dict[str, PropagatePendingForecastModelsMessageWriter] = {
        "label-set-validation": PropagatePendingForecastModelsMessageLabelSetValidation(channel),
        "impact-import": PropagatePendingForecastModelsMessageImpactImport(channel),
        "recommendation-set-workflow": PropagatePendingForecastModelsMessageRecommendationSetWorkflow(channel),
    }
    await route_propagate_pending_forecast_models_message(row, "recommendation-set-workflow", sinks)


async def route_propagate_pending_forecast_models_message(
    record: PropagatePendingForecastModelsMessageRecord,
    kind: str,
    sinks: dict[str,
    PropagatePendingForecastModelsMessageWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].apply(record)
