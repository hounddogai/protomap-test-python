"""Carry show id: reads acme.shows.v1.ShowCalculationService/EstimateShow and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_lifecycle_service_pb2 as analytics_v1_cohort_lifecycle_service_pb2
from acme.analytics.v1 import cohort_lifecycle_service_pb2_grpc as analytics_v1_cohort_lifecycle_service_pb2_grpc
from acme.customers.v1 import consent_record_sync_service_pb2 as customers_v1_consent_record_sync_service_pb2
from acme.customers.v1 import consent_record_sync_service_pb2_grpc as customers_v1_consent_record_sync_service_pb2_grpc
from acme.customers.v1 import (
    customer_segment_approval_service_pb2 as customers_v1_customer_segment_approval_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2_grpc as customers_v1_customer_segment_approval_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.shows.v1 import show_calculation_service_pb2 as shows_v1_show_calculation_service_pb2
from acme.shows.v1 import show_calculation_service_pb2_grpc as shows_v1_show_calculation_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryShowIdRecord:
    """What carry_show_id keeps of each EstimateShow response."""

    correlation_id: str
    status: str
    show_id: str


class CarryShowIdSink(Protocol):
    """Where carry_show_id hands each record."""

    async def write(self, record: CarryShowIdRecord) -> None: ...


class CarryShowIdConsentRecordSync:
    """Passes records to acme.customers.v1.ConsentRecordSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_sync_service_pb2_grpc.ConsentRecordSyncServiceStub(channel)

    async def write(self, record: CarryShowIdRecord) -> None:
        await self.stub.ResolveConsentRecordConflict(
            customers_v1_consent_record_sync_service_pb2.ResolveConsentRecordConflictRequest(
                consent_record=customers_v1_customers_pb2.ConsentRecord(source=record.show_id),
            ),
            timeout=5,
        )


class CarryShowIdCustomerSegmentApproval:
    """Hands records to acme.customers.v1.CustomerSegmentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_approval_service_pb2_grpc.CustomerSegmentApprovalServiceStub(channel)

    @retry_transient
    async def write(self, record: CarryShowIdRecord) -> None:
        await self.stub.SubmitCustomerSegment(
            customers_v1_customer_segment_approval_service_pb2.SubmitCustomerSegmentRequest(
                customer_segment_id=record.show_id,
                customer_segment=customers_v1_customers_pb2.CustomerSegment(name=record.correlation_id),
            ),
            timeout=5,
        )


class CarryShowIdCohortLifecycle:
    """Writes records to acme.analytics.v1.CohortLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_lifecycle_service_pb2_grpc.CohortLifecycleServiceStub(channel)

    async def write(self, record: CarryShowIdRecord) -> None:
        await self.stub.ActivateCohort(
            analytics_v1_cohort_lifecycle_service_pb2.ActivateCohortRequest(
                cohort_id=record.correlation_id,
                details=analytics_v1_cohort_lifecycle_service_pb2.ActivateCohortRequest.Details(
                    reason_code=record.status,
                ),
            ),
            timeout=5,
        )


async def carry_show_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.shows.v1.ShowCalculationService/EstimateShow and hands what it keeps to the sink of its kind."""
    upstream = shows_v1_show_calculation_service_pb2_grpc.ShowCalculationServiceStub(channel)
    reply = await upstream.EstimateShow(
        shows_v1_show_calculation_service_pb2.EstimateShowRequest(show_id="nightly-carry-show-id"),
        timeout=5,
    )
    item = CarryShowIdRecord(
        correlation_id=normalize(reply.result.correlation_id),
        status=normalize(reply.result.status),
        show_id=reply.show.show_id,
    )
    sinks: dict[str, CarryShowIdSink] = {
        "consent-record-sync": CarryShowIdConsentRecordSync(channel),
        "customer-segment-approval": CarryShowIdCustomerSegmentApproval(channel),
        "cohort-lifecycle": CarryShowIdCohortLifecycle(channel),
    }
    for kind, sink in sinks.items():
        if kind != "customer-segment-approval":
            continue
        await sink.write(item)
