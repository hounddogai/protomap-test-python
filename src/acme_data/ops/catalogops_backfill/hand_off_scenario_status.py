"""Hand off scenario status: reads acme.forecasting.v1.ScenarioCalculationService/SimulateScenario and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.forecasting.v1 import forecast_model_query_service_pb2 as forecasting_v1_forecast_model_query_service_pb2
from acme.forecasting.v1 import (
    forecast_model_query_service_pb2_grpc as forecasting_v1_forecast_model_query_service_pb2_grpc,
)
from acme.forecasting.v1 import scenario_calculation_service_pb2 as forecasting_v1_scenario_calculation_service_pb2
from acme.forecasting.v1 import (
    scenario_calculation_service_pb2_grpc as forecasting_v1_scenario_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_calculation_service_pb2 as labeling_v1_label_set_calculation_service_pb2
from acme.labeling.v1 import (
    label_set_calculation_service_pb2_grpc as labeling_v1_label_set_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2 as recommendations_v1_interaction_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2_grpc as recommendations_v1_interaction_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2


@dataclass(frozen=True)
class HandOffScenarioStatusRecord:
    """What hand_off_scenario_status keeps of each SimulateScenario response."""

    status: str
    message: str
    correlation_id: str
    subject: str


class HandOffScenarioStatusSink(Protocol):
    """Where hand_off_scenario_status hands each record."""

    async def push(self, record: HandOffScenarioStatusRecord) -> None: ...


class HandOffScenarioStatusLabelSetCalculation:
    """Hands records to acme.labeling.v1.LabelSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_calculation_service_pb2_grpc.LabelSetCalculationServiceStub(channel)

    async def push(self, record: HandOffScenarioStatusRecord) -> None:
        await self.stub.GetLabelSetRates(
            labeling_v1_label_set_calculation_service_pb2.GetLabelSetRatesRequest(
                label_set_id=record.status,
            ),
            timeout=30,
        )


class HandOffScenarioStatusForecastModelQuery:
    """Sends records to acme.forecasting.v1.ForecastModelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_query_service_pb2_grpc.ForecastModelQueryServiceStub(channel)

    async def push(self, record: HandOffScenarioStatusRecord) -> None:
        await self.stub.CountForecastModels(
            forecasting_v1_forecast_model_query_service_pb2.CountForecastModelsRequest(
                filter=forecasting_v1_forecast_model_query_service_pb2.CountForecastModelsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=30,
        )


class HandOffScenarioStatusInteractionCalculation:
    """Hands records to acme.recommendations.v1.InteractionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_calculation_service_pb2_grpc.InteractionCalculationServiceStub(
            channel,
        )

    async def push(self, record: HandOffScenarioStatusRecord) -> None:
        await self.stub.CalculateInteraction(
            recommendations_v1_interaction_calculation_service_pb2.CalculateInteractionRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(correlation_id=record.status),
            ),
            timeout=30,
        )


async def hand_off_scenario_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ScenarioCalculationService/SimulateScenario and hands what it keeps to the sink of
    its kind.
    """
    reader = forecasting_v1_scenario_calculation_service_pb2_grpc.ScenarioCalculationServiceStub(channel)
    response = await reader.SimulateScenario(
        forecasting_v1_scenario_calculation_service_pb2.SimulateScenarioRequest(scenario_id="current-hand-off-scenario-status"),
        timeout=30,
    )
    row = HandOffScenarioStatusRecord(
        status=response.result.status,
        message=response.result.message,
        correlation_id=response.result.correlation_id,
        subject=response.scenario.subject,
    )
    await act_on_hand_off_scenario_status(channel, "forecast-model-query", row)


async def act_on_hand_off_scenario_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffScenarioStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "label-set-calculation": lambda: HandOffScenarioStatusLabelSetCalculation(channel).push(record),
        "forecast-model-query": lambda: HandOffScenarioStatusForecastModelQuery(channel).push(record),
        "interaction-calculation": lambda: HandOffScenarioStatusInteractionCalculation(channel).push(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
