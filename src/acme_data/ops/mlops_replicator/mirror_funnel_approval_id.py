"""Mirror funnel approval id: reads acme.analytics.v1.FunnelApprovalService/DelegateFunnelApproval and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_approval_service_pb2 as analytics_v1_funnel_approval_service_pb2
from acme.analytics.v1 import funnel_approval_service_pb2_grpc as analytics_v1_funnel_approval_service_pb2_grpc
from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.customers.v1 import consent_record_sync_service_pb2 as customers_v1_consent_record_sync_service_pb2
from acme.customers.v1 import consent_record_sync_service_pb2_grpc as customers_v1_consent_record_sync_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorFunnelApprovalIdRecord:
    """What mirror_funnel_approval_id keeps of each DelegateFunnelApproval response."""

    reference_id: str
    status: str
    name: str


class MirrorFunnelApprovalIdDestination(Protocol):
    """Where mirror_funnel_approval_id hands each record."""

    async def send(self, record: MirrorFunnelApprovalIdRecord) -> None: ...


class MirrorFunnelApprovalIdConsentRecordSync:
    """Writes records to acme.customers.v1.ConsentRecordSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_sync_service_pb2_grpc.ConsentRecordSyncServiceStub(channel)

    async def send(self, record: MirrorFunnelApprovalIdRecord) -> None:
        await self.stub.PullConsentRecords(
            customers_v1_consent_record_sync_service_pb2.PullConsentRecordsRequest(
                details=customers_v1_consent_record_sync_service_pb2.PullConsentRecordsRequest.Details(
                    peer_region=record.reference_id,
                ),
            ),
            timeout=10,
        )


class MirrorFunnelApprovalIdAppointmentQuery:
    """Hands records to acme.appointments.v1.AppointmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: MirrorFunnelApprovalIdRecord) -> None:
        await self.stub.FindAppointments(
            appointments_v1_appointment_query_service_pb2.FindAppointmentsRequest(
                filter=appointments_v1_appointment_query_service_pb2.FindAppointmentsRequest.Filter(
                    query=record.reference_id,
                ),
            ),
            timeout=10,
        )


async def mirror_funnel_approval_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.FunnelApprovalService/DelegateFunnelApproval and hands what it keeps to the sink of
    its kind.
    """
    source = analytics_v1_funnel_approval_service_pb2_grpc.FunnelApprovalServiceStub(channel)
    found = await source.DelegateFunnelApproval(
        analytics_v1_funnel_approval_service_pb2.DelegateFunnelApprovalRequest(funnel_id="default-mirror-funnel-approval-id"),
        timeout=10,
    )
    row = MirrorFunnelApprovalIdRecord(
        reference_id=found.outcome.reference_id,
        status=normalize(found.result.status),
        name=found.funnel.name,
    )
    sinks: dict[str, MirrorFunnelApprovalIdDestination] = {
        "consent-record-sync": MirrorFunnelApprovalIdConsentRecordSync(channel),
        "appointment-query": MirrorFunnelApprovalIdAppointmentQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "consent-record-sync":
            continue
        await sink.send(row)
