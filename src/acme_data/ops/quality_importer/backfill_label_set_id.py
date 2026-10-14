"""Backfill label set id: reads acme.labeling.v1.LabelSetLifecycleService/RenewLabelSet and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.checkout.v1 import checkout_session_service_pb2 as checkout_v1_checkout_session_service_pb2
from acme.checkout.v1 import checkout_session_service_pb2_grpc as checkout_v1_checkout_session_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.labeling.v1 import label_set_lifecycle_service_pb2 as labeling_v1_label_set_lifecycle_service_pb2
from acme.labeling.v1 import label_set_lifecycle_service_pb2_grpc as labeling_v1_label_set_lifecycle_service_pb2_grpc
from acme.recommendations.v1 import (
    interaction_validation_service_pb2 as recommendations_v1_interaction_validation_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_validation_service_pb2_grpc as recommendations_v1_interaction_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillLabelSetIdRecord:
    """What backfill_label_set_id keeps of each RenewLabelSet response."""

    parent_id: str
    reference_id: str
    status: str


class BackfillLabelSetIdDestination(Protocol):
    """Where backfill_label_set_id hands each record."""

    async def deliver(self, record: BackfillLabelSetIdRecord) -> None: ...


class BackfillLabelSetIdCheckoutSession:
    """Sends records to acme.checkout.v1.CheckoutSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = checkout_v1_checkout_session_service_pb2_grpc.CheckoutSessionServiceStub(channel)

    @retry_transient
    async def deliver(self, record: BackfillLabelSetIdRecord) -> None:
        await self.stub.ListCheckoutSessions(
            checkout_v1_checkout_session_service_pb2.ListCheckoutSessionsRequest(
                order_by=record.reference_id,
                page=common_v1_paging_pb2.PageRequest(page_token=record.parent_id),
                filter=checkout_v1_checkout_session_service_pb2.ListCheckoutSessionsRequest.Filter(
                    region=record.status,
                ),
            ),
            timeout=5,
        )


class BackfillLabelSetIdInteractionValidation:
    """Hands records to acme.recommendations.v1.InteractionValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_validation_service_pb2_grpc.InteractionValidationServiceStub(channel)

    async def deliver(self, record: BackfillLabelSetIdRecord) -> None:
        await self.stub.ExplainInteractionDecision(
            recommendations_v1_interaction_validation_service_pb2.ExplainInteractionDecisionRequest(
                interaction=recommendations_v1_recommendations_pb2.Interaction(source=record.parent_id),
            ),
            timeout=5,
        )


async def backfill_label_set_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelSetLifecycleService/RenewLabelSet and hands what it keeps to the sink of its kind."""
    reader = labeling_v1_label_set_lifecycle_service_pb2_grpc.LabelSetLifecycleServiceStub(channel)
    reply = await reader.RenewLabelSet(
        labeling_v1_label_set_lifecycle_service_pb2.RenewLabelSetRequest(label_set_id="nightly-backfill-label-set-id"),
        timeout=5,
    )
    entry = BackfillLabelSetIdRecord(
        parent_id=normalize(reply.label_set.parent_id),
        reference_id=reply.outcome.reference_id,
        status=reply.outcome.status,
    )
    for sink in (
        BackfillLabelSetIdCheckoutSession(channel),
        BackfillLabelSetIdInteractionValidation(channel),
    ):
        await sink.deliver(entry)
