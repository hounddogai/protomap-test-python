"""Backfill preference message: reads acme.customers.v1.PreferenceValidationService/NormalizePreference and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import preference_validation_service_pb2 as customers_v1_preference_validation_service_pb2
from acme.customers.v1 import (
    preference_validation_service_pb2_grpc as customers_v1_preference_validation_service_pb2_grpc,
)
from acme.performers.v1 import performer_query_service_pb2 as performers_v1_performer_query_service_pb2
from acme.performers.v1 import performer_query_service_pb2_grpc as performers_v1_performer_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillPreferenceMessageRecord:
    """What backfill_preference_message keeps of each NormalizePreference response."""

    message: str
    description: str
    result_message: str


class BackfillPreferenceMessageSink(Protocol):
    """Where backfill_preference_message hands each record."""

    async def send(self, record: BackfillPreferenceMessageRecord) -> None: ...


class BackfillPreferenceMessagePerformerQuery:
    """Passes records to acme.performers.v1.PerformerQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = performers_v1_performer_query_service_pb2_grpc.PerformerQueryServiceStub(channel)

    async def send(self, record: BackfillPreferenceMessageRecord) -> None:
        await self.stub.BrowsePerformers(
            performers_v1_performer_query_service_pb2.BrowsePerformersRequest(
                filter=performers_v1_performer_query_service_pb2.BrowsePerformersRequest.Filter(
                    query=record.result_message,
                    region=record.message,
                    owner_id=record.description,
                ),
            ),
            timeout=30,
        )


class BackfillPreferenceMessageAppointmentQuery:
    """Hands records to acme.appointments.v1.AppointmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: BackfillPreferenceMessageRecord) -> None:
        await self.stub.SuggestAppointments(
            appointments_v1_appointment_query_service_pb2.SuggestAppointmentsRequest(
                filter=appointments_v1_appointment_query_service_pb2.SuggestAppointmentsRequest.Filter(
                    owner_id=record.message,
                    region=record.description,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.result_message),
            ),
            timeout=30,
        )


async def backfill_preference_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.PreferenceValidationService/NormalizePreference and hands what it keeps to the sink
    of its kind.
    """
    origin = customers_v1_preference_validation_service_pb2_grpc.PreferenceValidationServiceStub(channel)
    reply = await origin.NormalizePreference(
        customers_v1_preference_validation_service_pb2.NormalizePreferenceRequest(reason="main-backfill-preference-message"),
        timeout=30,
    )
    row = BackfillPreferenceMessageRecord(
        message=reply.outcome.message,
        description=reply.preference.description,
        result_message=normalize(reply.result.message),
    )
    sinks: list[BackfillPreferenceMessageSink] = [
        BackfillPreferenceMessagePerformerQuery(channel),
        BackfillPreferenceMessageAppointmentQuery(channel),
    ]
    await sinks[0].send(row)
