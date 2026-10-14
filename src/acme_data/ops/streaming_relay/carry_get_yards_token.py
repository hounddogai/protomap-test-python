"""Carry get yards token: reads acme.yards.v1.YardService/BatchGetYards and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.analytics.v1 import analytics_event_query_service_pb2 as analytics_v1_analytics_event_query_service_pb2
from acme.analytics.v1 import (
    analytics_event_query_service_pb2_grpc as analytics_v1_analytics_event_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import consent_record_sync_service_pb2 as customers_v1_consent_record_sync_service_pb2
from acme.customers.v1 import consent_record_sync_service_pb2_grpc as customers_v1_consent_record_sync_service_pb2_grpc
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.yards.v1 import yard_service_pb2 as yards_v1_yard_service_pb2
from acme.yards.v1 import yard_service_pb2_grpc as yards_v1_yard_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryGetYardsTokenRecord:
    """What carry_get_yards_token keeps of each BatchGetYards response."""

    next_page_token: str
    status: str


class CarryGetYardsTokenTarget(Protocol):
    """Where carry_get_yards_token hands each record."""

    async def write(self, record: CarryGetYardsTokenRecord) -> None: ...


class CarryGetYardsTokenAdmissionQuery:
    """Writes records to acme.admissions.v1.AdmissionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: CarryGetYardsTokenRecord) -> None:
        await self.stub.SuggestAdmissions(
            admissions_v1_admission_query_service_pb2.SuggestAdmissionsRequest(
                filter=admissions_v1_admission_query_service_pb2.SuggestAdmissionsRequest.Filter(
                    region=record.next_page_token,
                ),
                order_by=record.status,
            ),
            timeout=30,
        )


class CarryGetYardsTokenConsentRecordSync:
    """Sends records to acme.customers.v1.ConsentRecordSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_sync_service_pb2_grpc.ConsentRecordSyncServiceStub(channel)

    async def write(self, record: CarryGetYardsTokenRecord) -> None:
        await self.stub.ReconcileConsentRecords(
            customers_v1_consent_record_sync_service_pb2.ReconcileConsentRecordsRequest(
                details=customers_v1_consent_record_sync_service_pb2.ReconcileConsentRecordsRequest.Details(
                    cursor=record.status,
                ),
                consent_record=customers_v1_customers_pb2.ConsentRecord(source=record.next_page_token),
            ),
            timeout=30,
        )


class CarryGetYardsTokenAnalyticsEventQuery:
    """Writes records to acme.analytics.v1.AnalyticsEventQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_event_query_service_pb2_grpc.AnalyticsEventQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: CarryGetYardsTokenRecord) -> None:
        await self.stub.FindAnalyticsEvents(
            analytics_v1_analytics_event_query_service_pb2.FindAnalyticsEventsRequest(
                order_by=record.status,
                page=common_v1_paging_pb2.PageRequest(page_token=record.next_page_token),
            ),
            timeout=30,
        )


async def carry_get_yards_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.yards.v1.YardService/BatchGetYards and hands what it keeps to the sink of its kind."""
    reader = yards_v1_yard_service_pb2_grpc.YardServiceStub(channel)
    got = await reader.BatchGetYards(yards_v1_yard_service_pb2.BatchGetYardsRequest(), timeout=30)
    row = CarryGetYardsTokenRecord(
        next_page_token=normalize(got.page_info.next_page_token),
        status=normalize(got.result.status),
    )
    sinks: dict[str, CarryGetYardsTokenTarget] = {
        "admission-query": CarryGetYardsTokenAdmissionQuery(channel),
        "consent-record-sync": CarryGetYardsTokenConsentRecordSync(channel),
        "analytics-event-query": CarryGetYardsTokenAnalyticsEventQuery(channel),
    }
    sink = sinks.get(os.environ.get("CARRY_GET_YARDS_TOKEN_TARGET", ""))
    if sink is None:
        return
    await sink.write(row)
