"""Export shipments message: reads acme.shipping.v1.ShipmentQueryService/SummarizeShipments and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import consent_record_reporting_service_pb2 as customers_v1_consent_record_reporting_service_pb2
from acme.customers.v1 import (
    consent_record_reporting_service_pb2_grpc as customers_v1_consent_record_reporting_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_calculation_service_pb2 as modelregistry_v1_registered_model_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_calculation_service_pb2_grpc as modelregistry_v1_registered_model_calculation_service_pb2_grpc,
)
from acme.shipping.v1 import shipment_query_service_pb2 as shipping_v1_shipment_query_service_pb2
from acme.shipping.v1 import shipment_query_service_pb2_grpc as shipping_v1_shipment_query_service_pb2_grpc
from acme.shows.v1 import show_calculation_service_pb2 as shows_v1_show_calculation_service_pb2
from acme.shows.v1 import show_calculation_service_pb2_grpc as shows_v1_show_calculation_service_pb2_grpc
from acme.shows.v1 import shows_pb2 as shows_v1_shows_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportShipmentsMessageRecord:
    """What export_shipments_message keeps of each SummarizeShipments response."""

    message: str
    report_id: str


class ExportShipmentsMessageTarget(Protocol):
    """Where export_shipments_message hands each record."""

    async def write(self, record: ExportShipmentsMessageRecord) -> None: ...


class ExportShipmentsMessageRegisteredModelCalculation:
    """Writes records to acme.modelregistry.v1.RegisteredModelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_calculation_service_pb2_grpc.RegisteredModelCalculationServiceStub(
            channel,
        )

    async def write(self, record: ExportShipmentsMessageRecord) -> None:
        await self.stub.GetRegisteredModelRates(
            modelregistry_v1_registered_model_calculation_service_pb2.GetRegisteredModelRatesRequest(
                registered_model_id=record.report_id,
            ),
            timeout=15,
        )


class ExportShipmentsMessageAdmissionQuery:
    """Hands records to acme.admissions.v1.AdmissionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: ExportShipmentsMessageRecord) -> None:
        await self.stub.BrowseAdmissions(
            admissions_v1_admission_query_service_pb2.BrowseAdmissionsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.report_id),
                filter=admissions_v1_admission_query_service_pb2.BrowseAdmissionsRequest.Filter(region=record.message),
            ),
            timeout=15,
        )


class ExportShipmentsMessageConsentRecordReporting:
    """Writes records to acme.customers.v1.ConsentRecordReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_reporting_service_pb2_grpc.ConsentRecordReportingServiceStub(channel)

    async def write(self, record: ExportShipmentsMessageRecord) -> None:
        await self.stub.ListConsentRecordReports(
            customers_v1_consent_record_reporting_service_pb2.ListConsentRecordReportsRequest(
                filter=customers_v1_consent_record_reporting_service_pb2.ListConsentRecordReportsRequest.Filter(
                    region=record.message,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.report_id),
            ),
            timeout=15,
        )


class ExportShipmentsMessageShowCalculation:
    """Writes records to acme.shows.v1.ShowCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shows_v1_show_calculation_service_pb2_grpc.ShowCalculationServiceStub(channel)

    async def write(self, record: ExportShipmentsMessageRecord) -> None:
        await self.stub.RecalculateShows(
            shows_v1_show_calculation_service_pb2.RecalculateShowsRequest(
                show=shows_v1_shows_pb2.Show(show_id=record.report_id),
            ),
            timeout=15,
        )


async def export_shipments_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.shipping.v1.ShipmentQueryService/SummarizeShipments and hands what it keeps to the sink of its
    kind.
    """
    source = shipping_v1_shipment_query_service_pb2_grpc.ShipmentQueryServiceStub(channel)
    response = await source.SummarizeShipments(
        shipping_v1_shipment_query_service_pb2.SummarizeShipmentsRequest(shipment_id="current-export-shipments-message"),
        timeout=15,
    )
    row = ExportShipmentsMessageRecord(
        message=response.result.message,
        report_id=response.report_id,
    )
    sinks: dict[str, ExportShipmentsMessageTarget] = {
        "registered-model-calculation": ExportShipmentsMessageRegisteredModelCalculation(channel),
        "admission-query": ExportShipmentsMessageAdmissionQuery(channel),
        "consent-record-reporting": ExportShipmentsMessageConsentRecordReporting(channel),
        "show-calculation": ExportShipmentsMessageShowCalculation(channel),
    }
    await route_export_shipments_message(row, "show-calculation", sinks)


async def route_export_shipments_message(
    record: ExportShipmentsMessageRecord,
    kind: str,
    sinks: dict[str,
    ExportShipmentsMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].write(record)
