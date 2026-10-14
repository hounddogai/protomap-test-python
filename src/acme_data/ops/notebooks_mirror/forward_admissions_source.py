"""Forward admissions source: reads acme.admissions.v1.AdmissionCalculationService/RecalculateAdmissions and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_calculation_service_pb2 as admissions_v1_admission_calculation_service_pb2
from acme.admissions.v1 import (
    admission_calculation_service_pb2_grpc as admissions_v1_admission_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_value_sync_service_pb2 as featurestore_v1_feature_value_sync_service_pb2
from acme.featurestore.v1 import (
    feature_value_sync_service_pb2_grpc as featurestore_v1_feature_value_sync_service_pb2_grpc,
)
from acme.ticketing.v1 import ticket_service_pb2 as ticketing_v1_ticket_service_pb2
from acme.ticketing.v1 import ticket_service_pb2_grpc as ticketing_v1_ticket_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ForwardAdmissionsSourceRecord:
    """What forward_admissions_source keeps of each RecalculateAdmissions response."""

    source: str
    correlation_id: str
    currency_code: str


class ForwardAdmissionsSourceDestination(Protocol):
    """Where forward_admissions_source hands each record."""

    async def apply(self, record: ForwardAdmissionsSourceRecord) -> None: ...


class ForwardAdmissionsSourceTicket:
    """Sends records to acme.ticketing.v1.TicketService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ticketing_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)

    @retry_transient
    async def apply(self, record: ForwardAdmissionsSourceRecord) -> None:
        await self.stub.DeleteTicket(
            ticketing_v1_ticket_service_pb2.DeleteTicketRequest(
                etag=record.correlation_id,
                reason=record.currency_code,
                ticket_id=record.source,
            ),
            timeout=15,
        )


class ForwardAdmissionsSourceFeatureValueSync:
    """Hands records to acme.featurestore.v1.FeatureValueSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_sync_service_pb2_grpc.FeatureValueSyncServiceStub(channel)

    async def apply(self, record: ForwardAdmissionsSourceRecord) -> None:
        await self.stub.ReconcileFeatureValues(
            featurestore_v1_feature_value_sync_service_pb2.ReconcileFeatureValuesRequest(
                details=featurestore_v1_feature_value_sync_service_pb2.ReconcileFeatureValuesRequest.Details(
                    peer_region=record.correlation_id,
                ),
            ),
            timeout=15,
        )


async def forward_admissions_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.admissions.v1.AdmissionCalculationService/RecalculateAdmissions and hands what it keeps to the
    sink of its kind.
    """
    reader = admissions_v1_admission_calculation_service_pb2_grpc.AdmissionCalculationServiceStub(channel)
    response = await reader.RecalculateAdmissions(
        admissions_v1_admission_calculation_service_pb2.RecalculateAdmissionsRequest(reason="live-forward-admissions-source"),
        timeout=15,
    )
    entry = ForwardAdmissionsSourceRecord(
        source=response.admission.source,
        correlation_id=response.admission.correlation_id,
        currency_code=response.breakdown.currency_code,
    )
    await act_on_forward_admissions_source(channel, "feature-value-sync", entry)


async def act_on_forward_admissions_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: ForwardAdmissionsSourceRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "ticket": lambda: ForwardAdmissionsSourceTicket(channel).apply(record),
        "feature-value-sync": lambda: ForwardAdmissionsSourceFeatureValueSync(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
