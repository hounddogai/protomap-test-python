"""Carry recommendation model id: reads
acme.recommendations.v1.RecommendationModelValidationService/NormalizeRecommendationModel and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import entity_calculation_service_pb2 as featurestore_v1_entity_calculation_service_pb2
from acme.featurestore.v1 import (
    entity_calculation_service_pb2_grpc as featurestore_v1_entity_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_validation_service_pb2 as labeling_v1_label_set_validation_service_pb2
from acme.labeling.v1 import label_set_validation_service_pb2_grpc as labeling_v1_label_set_validation_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2 as recommendations_v1_recommendation_model_validation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2_grpc as recommendations_v1_recommendation_model_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryRecommendationModelIdRecord:
    """What carry_recommendation_model_id keeps of each NormalizeRecommendationModel response."""

    recommendation_model_id: str
    status: str
    code: str


class CarryRecommendationModelIdWriter(Protocol):
    """Where carry_recommendation_model_id hands each record."""

    async def deliver(self, record: CarryRecommendationModelIdRecord) -> None: ...


class CarryRecommendationModelIdLabelSetValidation:
    """Hands records to acme.labeling.v1.LabelSetValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_validation_service_pb2_grpc.LabelSetValidationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryRecommendationModelIdRecord) -> None:
        await self.stub.LintLabelSets(
            labeling_v1_label_set_validation_service_pb2.LintLabelSetsRequest(
                label_set_id=record.code,
            ),
            timeout=30,
        )


class CarryRecommendationModelIdEntityCalculation:
    """Writes records to acme.featurestore.v1.EntityCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_calculation_service_pb2_grpc.EntityCalculationServiceStub(channel)

    async def deliver(self, record: CarryRecommendationModelIdRecord) -> None:
        await self.stub.ExplainEntityCalculation(
            featurestore_v1_entity_calculation_service_pb2.ExplainEntityCalculationRequest(
                entity_id=record.code,
                reason=record.recommendation_model_id,
            ),
            timeout=30,
        )


class CarryRecommendationModelIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: CarryRecommendationModelIdRecord) -> None:
        log.info("no sink for record %s", record.recommendation_model_id)


async def carry_recommendation_model_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.recommendations.v1.RecommendationModelValidationService/NormalizeRecommendationModel and hands
    what it keeps to the sink of its kind.
    """
    reader = recommendations_v1_recommendation_model_validation_service_pb2_grpc.RecommendationModelValidationServiceStub(
        channel,
    )
    response = await reader.NormalizeRecommendationModel(
        recommendations_v1_recommendation_model_validation_service_pb2.NormalizeRecommendationModelRequest(recommendation_model_id="main-carry-recommendation-model-id"),
        timeout=30,
    )
    record = CarryRecommendationModelIdRecord(
        recommendation_model_id=response.recommendation_model.recommendation_model_id,
        status=normalize(response.outcome.status),
        code=response.recommendation_model.code,
    )
    await deliver_carry_recommendation_model_id(channel, "label-set-validation", record)


async def deliver_carry_recommendation_model_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryRecommendationModelIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: CarryRecommendationModelIdWriter
    match kind:
        case "label-set-validation":
            sink = CarryRecommendationModelIdLabelSetValidation(channel)
        case "entity-calculation":
            sink = CarryRecommendationModelIdEntityCalculation(channel)
        case _:
            sink = CarryRecommendationModelIdLogOnly()
    await sink.deliver(record)
