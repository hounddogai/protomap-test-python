"""Backfill venues message: reads acme.venues.v1.VenueQueryService/FindVenues and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.checkout.v1 import checkout_session_service_pb2 as checkout_v1_checkout_session_service_pb2
from acme.checkout.v1 import checkout_session_service_pb2_grpc as checkout_v1_checkout_session_service_pb2_grpc
from acme.datasets.v1 import dataset_version_workflow_service_pb2 as datasets_v1_dataset_version_workflow_service_pb2
from acme.datasets.v1 import (
    dataset_version_workflow_service_pb2_grpc as datasets_v1_dataset_version_workflow_service_pb2_grpc,
)
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.risk.v1 import risk_register_query_service_pb2 as risk_v1_risk_register_query_service_pb2
from acme.risk.v1 import risk_register_query_service_pb2_grpc as risk_v1_risk_register_query_service_pb2_grpc
from acme.venues.v1 import venue_query_service_pb2 as venues_v1_venue_query_service_pb2
from acme.venues.v1 import venue_query_service_pb2_grpc as venues_v1_venue_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillVenuesMessageRecord:
    """What backfill_venues_message keeps of each FindVenues response."""

    message: str
    correlation_id: str


class BackfillVenuesMessageTarget(Protocol):
    """Where backfill_venues_message hands each record."""

    async def send(self, record: BackfillVenuesMessageRecord) -> None: ...


class BackfillVenuesMessageCheckoutSession:
    """Hands records to acme.checkout.v1.CheckoutSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = checkout_v1_checkout_session_service_pb2_grpc.CheckoutSessionServiceStub(channel)

    @retry_transient
    async def send(self, record: BackfillVenuesMessageRecord) -> None:
        await self.stub.GetCheckoutSession(
            checkout_v1_checkout_session_service_pb2.GetCheckoutSessionRequest(
                checkout_session_id=record.message,
            ),
            timeout=10,
        )


class BackfillVenuesMessageDatasetVersionWorkflow:
    """Sends records to acme.datasets.v1.DatasetVersionWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_workflow_service_pb2_grpc.DatasetVersionWorkflowServiceStub(channel)

    async def send(self, record: BackfillVenuesMessageRecord) -> None:
        await self.stub.AdvanceDatasetVersionWorkflow(
            datasets_v1_dataset_version_workflow_service_pb2.AdvanceDatasetVersionWorkflowRequest(
                dataset_version=datasets_v1_datasets_pb2.DatasetVersion(dataset_version_id=record.message),
            ),
            timeout=10,
        )


class BackfillVenuesMessageRiskRegisterQuery:
    """Sends records to acme.risk.v1.RiskRegisterQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = risk_v1_risk_register_query_service_pb2_grpc.RiskRegisterQueryServiceStub(channel)

    async def send(self, record: BackfillVenuesMessageRecord) -> None:
        await self.stub.PeekRiskRegister(
            risk_v1_risk_register_query_service_pb2.PeekRiskRegisterRequest(
                risk_register_id=record.correlation_id,
            ),
            timeout=10,
        )


async def backfill_venues_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.venues.v1.VenueQueryService/FindVenues and hands what it keeps to the sink of its kind."""
    upstream = venues_v1_venue_query_service_pb2_grpc.VenueQueryServiceStub(channel)
    reply = await upstream.FindVenues(
        venues_v1_venue_query_service_pb2.FindVenuesRequest(order_by="live-backfill-venues-message"),
        timeout=10,
    )
    record = BackfillVenuesMessageRecord(
        message=normalize(reply.result.message),
        correlation_id=reply.result.correlation_id,
    )
    await act_on_backfill_venues_message(channel, "dataset-version-workflow", record)


async def act_on_backfill_venues_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillVenuesMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "checkout-session": lambda: BackfillVenuesMessageCheckoutSession(channel).send(record),
        "dataset-version-workflow": lambda: BackfillVenuesMessageDatasetVersionWorkflow(channel).send(record),
        "risk-register-query": lambda: BackfillVenuesMessageRiskRegisterQuery(channel).send(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
