"""Mirror concession stands id: reads acme.concessions.v1.ConcessionStandQueryService/CountConcessionStands and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.concessions.v1 import concession_stand_query_service_pb2 as concessions_v1_concession_stand_query_service_pb2
from acme.concessions.v1 import (
    concession_stand_query_service_pb2_grpc as concessions_v1_concession_stand_query_service_pb2_grpc,
)
from acme.customers.v1 import (
    consent_record_calculation_service_pb2 as customers_v1_consent_record_calculation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_calculation_service_pb2_grpc as customers_v1_consent_record_calculation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.documents.v1 import document_service_pb2 as documents_v1_document_service_pb2
from acme.documents.v1 import document_service_pb2_grpc as documents_v1_document_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2 as featurestore_v1_feature_view_reporting_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2_grpc as featurestore_v1_feature_view_reporting_service_pb2_grpc,
)


@dataclass(frozen=True)
class MirrorConcessionStandsIdRecord:
    """What mirror_concession_stands_id keeps of each CountConcessionStands response."""

    correlation_id: str
    status: str


class MirrorConcessionStandsIdSink(Protocol):
    """Where mirror_concession_stands_id hands each record."""

    async def push(self, record: MirrorConcessionStandsIdRecord) -> None: ...


class MirrorConcessionStandsIdConsentRecordCalculation:
    """Sends records to acme.customers.v1.ConsentRecordCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_calculation_service_pb2_grpc.ConsentRecordCalculationServiceStub(
            channel,
        )

    async def push(self, record: MirrorConcessionStandsIdRecord) -> None:
        await self.stub.QuoteConsentRecord(
            customers_v1_consent_record_calculation_service_pb2.QuoteConsentRecordRequest(
                consent_record=customers_v1_customers_pb2.ConsentRecord(consent_record_id=record.status),
            ),
            timeout=15,
        )


class MirrorConcessionStandsIdDocument:
    """Sends records to acme.documents.v1.DocumentService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_service_pb2_grpc.DocumentServiceStub(channel)

    async def push(self, record: MirrorConcessionStandsIdRecord) -> None:
        await self.stub.ListDocuments(
            documents_v1_document_service_pb2.ListDocumentsRequest(
                filter=documents_v1_document_service_pb2.ListDocumentsRequest.Filter(owner_id=record.status),
            ),
            timeout=15,
        )


class MirrorConcessionStandsIdFeatureViewReporting:
    """Hands records to acme.featurestore.v1.FeatureViewReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_reporting_service_pb2_grpc.FeatureViewReportingServiceStub(channel)

    async def push(self, record: MirrorConcessionStandsIdRecord) -> None:
        await self.stub.ListFeatureViewReports(
            featurestore_v1_feature_view_reporting_service_pb2.ListFeatureViewReportsRequest(
                filter=featurestore_v1_feature_view_reporting_service_pb2.ListFeatureViewReportsRequest.Filter(
                    query=record.correlation_id,
                ),
                order_by=record.status,
            ),
            timeout=15,
        )


async def mirror_concession_stands_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.concessions.v1.ConcessionStandQueryService/CountConcessionStands and hands what it keeps to the
    sink of its kind.
    """
    origin = concessions_v1_concession_stand_query_service_pb2_grpc.ConcessionStandQueryServiceStub(channel)
    found = await origin.CountConcessionStands(
        concessions_v1_concession_stand_query_service_pb2.CountConcessionStandsRequest(order_by="default-mirror-concession-stands-id"),
        timeout=15,
    )
    row = MirrorConcessionStandsIdRecord(
        correlation_id=found.result.correlation_id,
        status=found.result.status,
    )
    sinks: dict[str, MirrorConcessionStandsIdSink] = {
        "consent-record-calculation": MirrorConcessionStandsIdConsentRecordCalculation(channel),
        "document": MirrorConcessionStandsIdDocument(channel),
        "feature-view-reporting": MirrorConcessionStandsIdFeatureViewReporting(channel),
    }
    await route_mirror_concession_stands_id(row, "document", sinks)


async def route_mirror_concession_stands_id(
    record: MirrorConcessionStandsIdRecord,
    kind: str,
    sinks: dict[str,
    MirrorConcessionStandsIdSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.push(record)
