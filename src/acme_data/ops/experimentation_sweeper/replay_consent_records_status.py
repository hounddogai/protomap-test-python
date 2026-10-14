"""Replay consent records status: reads acme.customers.v1.ConsentRecordCalculationService/RecalculateConsentRecords
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.catalog.v1 import product_query_service_pb2 as catalog_v1_product_query_service_pb2
from acme.catalog.v1 import product_query_service_pb2_grpc as catalog_v1_product_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.corporateevents.v1 import corporate_event_service_pb2 as corporateevents_v1_corporate_event_service_pb2
from acme.corporateevents.v1 import (
    corporate_event_service_pb2_grpc as corporateevents_v1_corporate_event_service_pb2_grpc,
)
from acme.corporateevents.v1 import corporateevents_pb2 as corporateevents_v1_corporateevents_pb2
from acme.customers.v1 import (
    consent_record_calculation_service_pb2 as customers_v1_consent_record_calculation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_calculation_service_pb2_grpc as customers_v1_consent_record_calculation_service_pb2_grpc,
)
from acme.prescriptions.v1 import prescription_query_service_pb2 as prescriptions_v1_prescription_query_service_pb2
from acme.prescriptions.v1 import (
    prescription_query_service_pb2_grpc as prescriptions_v1_prescription_query_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayConsentRecordsStatusRecord:
    """What replay_consent_records_status keeps of each RecalculateConsentRecords response."""

    status: str
    kind: str
    correlation_id: str


class ReplayConsentRecordsStatusSink(Protocol):
    """Where replay_consent_records_status hands each record."""

    async def deliver(self, record: ReplayConsentRecordsStatusRecord) -> None: ...


class ReplayConsentRecordsStatusPrescriptionQuery:
    """Hands records to acme.prescriptions.v1.PrescriptionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_query_service_pb2_grpc.PrescriptionQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: ReplayConsentRecordsStatusRecord) -> None:
        await self.stub.FindPrescriptions(
            prescriptions_v1_prescription_query_service_pb2.FindPrescriptionsRequest(
                filter=prescriptions_v1_prescription_query_service_pb2.FindPrescriptionsRequest.Filter(
                    query=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class ReplayConsentRecordsStatusProductQuery:
    """Passes records to acme.catalog.v1.ProductQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = catalog_v1_product_query_service_pb2_grpc.ProductQueryServiceStub(channel)

    async def deliver(self, record: ReplayConsentRecordsStatusRecord) -> None:
        await self.stub.CountProducts(
            catalog_v1_product_query_service_pb2.CountProductsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
                filter=catalog_v1_product_query_service_pb2.CountProductsRequest.Filter(
                    owner_id=record.status,
                    region=record.kind,
                ),
            ),
            timeout=30,
        )


class ReplayConsentRecordsStatusCorporateEvent:
    """Writes records to acme.corporateevents.v1.CorporateEventService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = corporateevents_v1_corporate_event_service_pb2_grpc.CorporateEventServiceStub(channel)

    async def deliver(self, record: ReplayConsentRecordsStatusRecord) -> None:
        await self.stub.CloneCorporateEvent(
            corporateevents_v1_corporate_event_service_pb2.CloneCorporateEventRequest(
                request_id=record.status,
                corporate_event=corporateevents_v1_corporateevents_pb2.CorporateEvent(
                    corporate_event_id=record.correlation_id,
                    title=record.kind,
                ),
            ),
            timeout=30,
        )


async def replay_consent_records_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.ConsentRecordCalculationService/RecalculateConsentRecords and hands what it keeps to
    the sink of its kind.
    """
    source = customers_v1_consent_record_calculation_service_pb2_grpc.ConsentRecordCalculationServiceStub(channel)
    response = await source.RecalculateConsentRecords(
        customers_v1_consent_record_calculation_service_pb2.RecalculateConsentRecordsRequest(consent_record_id="primary-replay-consent-records-status"),
        timeout=30,
    )
    entry = ReplayConsentRecordsStatusRecord(
        status=response.result.status,
        kind=response.consent_record.kind,
        correlation_id=response.result.correlation_id,
    )
    await act_on_replay_consent_records_status(channel, "corporate-event", entry)


async def act_on_replay_consent_records_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayConsentRecordsStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "prescription-query": lambda: ReplayConsentRecordsStatusPrescriptionQuery(channel).deliver(record),
        "product-query": lambda: ReplayConsentRecordsStatusProductQuery(channel).deliver(record),
        "corporate-event": lambda: ReplayConsentRecordsStatusCorporateEvent(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
