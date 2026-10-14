"""Export checkout session message: reads acme.checkout.v1.CheckoutSessionService/CreateCheckoutSession and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.checkout.v1 import checkout_session_service_pb2 as checkout_v1_checkout_session_service_pb2
from acme.checkout.v1 import checkout_session_service_pb2_grpc as checkout_v1_checkout_session_service_pb2_grpc
from acme.featurestore.v1 import entity_validation_service_pb2 as featurestore_v1_entity_validation_service_pb2
from acme.featurestore.v1 import (
    entity_validation_service_pb2_grpc as featurestore_v1_entity_validation_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.lineage.v1 import impact_workflow_service_pb2 as lineage_v1_impact_workflow_service_pb2
from acme.lineage.v1 import impact_workflow_service_pb2_grpc as lineage_v1_impact_workflow_service_pb2_grpc
from acme.promotions.v1 import promotion_calculation_service_pb2 as promotions_v1_promotion_calculation_service_pb2
from acme.promotions.v1 import (
    promotion_calculation_service_pb2_grpc as promotions_v1_promotion_calculation_service_pb2_grpc,
)
from acme.promotions.v1 import promotions_pb2 as promotions_v1_promotions_pb2

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportCheckoutSessionMessageRecord:
    """What export_checkout_session_message keeps of each CreateCheckoutSession response."""

    message: str
    status: str
    notes: str
    checkout_session_id: str


class ExportCheckoutSessionMessageTarget(Protocol):
    """Where export_checkout_session_message hands each record."""

    async def apply(self, record: ExportCheckoutSessionMessageRecord) -> None: ...


class ExportCheckoutSessionMessageEntityValidation:
    """Writes records to acme.featurestore.v1.EntityValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_validation_service_pb2_grpc.EntityValidationServiceStub(channel)

    async def apply(self, record: ExportCheckoutSessionMessageRecord) -> None:
        await self.stub.ExplainEntityDecision(
            featurestore_v1_entity_validation_service_pb2.ExplainEntityDecisionRequest(
                entity_id=record.notes,
                details=featurestore_v1_entity_validation_service_pb2.ExplainEntityDecisionRequest.Details(
                    locale=record.status,
                ),
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.message),
            ),
            timeout=30,
        )


class ExportCheckoutSessionMessagePromotionCalculation:
    """Sends records to acme.promotions.v1.PromotionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = promotions_v1_promotion_calculation_service_pb2_grpc.PromotionCalculationServiceStub(channel)

    async def apply(self, record: ExportCheckoutSessionMessageRecord) -> None:
        await self.stub.SimulatePromotion(
            promotions_v1_promotion_calculation_service_pb2.SimulatePromotionRequest(
                promotion=promotions_v1_promotions_pb2.Promotion(name=record.status),
                details=promotions_v1_promotion_calculation_service_pb2.SimulatePromotionRequest.Details(
                    currency_code=record.notes,
                ),
            ),
            timeout=30,
        )


class ExportCheckoutSessionMessageImpactWorkflow:
    """Hands records to acme.lineage.v1.ImpactWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_workflow_service_pb2_grpc.ImpactWorkflowServiceStub(channel)

    async def apply(self, record: ExportCheckoutSessionMessageRecord) -> None:
        await self.stub.ListImpactWorkflows(
            lineage_v1_impact_workflow_service_pb2.ListImpactWorkflowsRequest(
                order_by=record.notes,
            ),
            timeout=30,
        )


class ExportCheckoutSessionMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: ExportCheckoutSessionMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def export_checkout_session_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.checkout.v1.CheckoutSessionService/CreateCheckoutSession and hands what it keeps to the sink of
    its kind.
    """
    source = checkout_v1_checkout_session_service_pb2_grpc.CheckoutSessionServiceStub(channel)
    found = await source.CreateCheckoutSession(
        checkout_v1_checkout_session_service_pb2.CreateCheckoutSessionRequest(request_id="nightly-export-checkout-session-message"),
        timeout=30,
    )
    entry = ExportCheckoutSessionMessageRecord(
        message=found.result.message,
        status=normalize(found.result.status),
        notes=found.checkout_session.notes,
        checkout_session_id=found.checkout_session.checkout_session_id,
    )
    await dispatch_export_checkout_session_message(channel, "promotion-calculation", entry)


async def dispatch_export_checkout_session_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportCheckoutSessionMessageRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = ExportCheckoutSessionMessageLogOnly().apply
    if kind == "entity-validation":
        write = ExportCheckoutSessionMessageEntityValidation(channel).apply
    elif kind == "promotion-calculation":
        write = ExportCheckoutSessionMessagePromotionCalculation(channel).apply
    elif kind == "impact-workflow":
        write = ExportCheckoutSessionMessageImpactWorkflow(channel).apply
    await write(record)
