"""Copy conversation id: reads acme.messaging.v1.ConversationCalculationService/CalculateConversation and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.experiments.v1 import experiment_query_service_pb2 as experiments_v1_experiment_query_service_pb2
from acme.experiments.v1 import experiment_query_service_pb2_grpc as experiments_v1_experiment_query_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_view_calculation_service_pb2 as featurestore_v1_feature_view_calculation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_calculation_service_pb2_grpc as featurestore_v1_feature_view_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2 as forecasting_v1_demand_forecast_validation_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2_grpc as forecasting_v1_demand_forecast_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.messaging.v1 import conversation_calculation_service_pb2 as messaging_v1_conversation_calculation_service_pb2
from acme.messaging.v1 import (
    conversation_calculation_service_pb2_grpc as messaging_v1_conversation_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CopyConversationIdRecord:
    """What copy_conversation_id keeps of each CalculateConversation response."""

    correlation_id: str
    message: str
    status: str
    currency_code: str


class CopyConversationIdDestination(Protocol):
    """Where copy_conversation_id hands each record."""

    async def push(self, record: CopyConversationIdRecord) -> None: ...


class CopyConversationIdExperimentQuery:
    """Writes records to acme.experiments.v1.ExperimentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = experiments_v1_experiment_query_service_pb2_grpc.ExperimentQueryServiceStub(channel)

    async def push(self, record: CopyConversationIdRecord) -> None:
        await self.stub.CountExperiments(
            experiments_v1_experiment_query_service_pb2.CountExperimentsRequest(
                order_by=record.correlation_id,
            ),
            timeout=5,
        )


class CopyConversationIdFeatureViewCalculation:
    """Hands records to acme.featurestore.v1.FeatureViewCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_calculation_service_pb2_grpc.FeatureViewCalculationServiceStub(channel)

    async def push(self, record: CopyConversationIdRecord) -> None:
        await self.stub.EstimateFeatureView(
            featurestore_v1_feature_view_calculation_service_pb2.EstimateFeatureViewRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(name=record.currency_code),
            ),
            timeout=5,
        )


class CopyConversationIdDemandForecastValidation:
    """Hands records to acme.forecasting.v1.DemandForecastValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_validation_service_pb2_grpc.DemandForecastValidationServiceStub(
            channel,
        )

    async def push(self, record: CopyConversationIdRecord) -> None:
        await self.stub.CheckDemandForecastEligibility(
            forecasting_v1_demand_forecast_validation_service_pb2.CheckDemandForecastEligibilityRequest(
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(demand_forecast_id=record.status),
            ),
            timeout=5,
        )


class CopyConversationIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: CopyConversationIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def copy_conversation_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.messaging.v1.ConversationCalculationService/CalculateConversation and hands what it keeps to the
    sink of its kind.
    """
    reader = messaging_v1_conversation_calculation_service_pb2_grpc.ConversationCalculationServiceStub(channel)
    reply = await reader.CalculateConversation(
        messaging_v1_conversation_calculation_service_pb2.CalculateConversationRequest(reason="primary-copy-conversation-id"),
        timeout=5,
    )
    row = CopyConversationIdRecord(
        correlation_id=reply.result.correlation_id,
        message=reply.result.message,
        status=reply.result.status,
        currency_code=normalize(reply.breakdown.currency_code),
    )
    await dispatch_copy_conversation_id(channel, "feature-view-calculation", row)


async def dispatch_copy_conversation_id(channel: grpc.aio.Channel, kind: str, record: CopyConversationIdRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = CopyConversationIdLogOnly().push
    if kind == "experiment-query":
        write = CopyConversationIdExperimentQuery(channel).push
    elif kind == "feature-view-calculation":
        write = CopyConversationIdFeatureViewCalculation(channel).push
    elif kind == "demand-forecast-validation":
        write = CopyConversationIdDemandForecastValidation(channel).push
    await write(record)
