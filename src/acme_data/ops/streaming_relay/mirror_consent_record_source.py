"""Mirror consent record source: reads acme.customers.v1.ConsentRecordApprovalService/RejectConsentRecord and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_approval_service_pb2 as customers_v1_consent_record_approval_service_pb2
from acme.customers.v1 import (
    consent_record_approval_service_pb2_grpc as customers_v1_consent_record_approval_service_pb2_grpc,
)
from acme.datahub.v1 import workspace_reporting_service_pb2 as datahub_v1_workspace_reporting_service_pb2
from acme.datahub.v1 import workspace_reporting_service_pb2_grpc as datahub_v1_workspace_reporting_service_pb2_grpc
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.media.v1 import media_pb2 as media_v1_media_pb2
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2 as modelregistry_v1_registered_model_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2_grpc as modelregistry_v1_registered_model_reporting_service_pb2_grpc,
)
from acme.shipping.v1 import shipment_query_service_pb2 as shipping_v1_shipment_query_service_pb2
from acme.shipping.v1 import shipment_query_service_pb2_grpc as shipping_v1_shipment_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorConsentRecordSourceRecord:
    """What mirror_consent_record_source keeps of each RejectConsentRecord response."""

    source: str
    kind: str
    status: str


class MirrorConsentRecordSourceDestination(Protocol):
    """Where mirror_consent_record_source hands each record."""

    async def apply(self, record: MirrorConsentRecordSourceRecord) -> None: ...


class MirrorConsentRecordSourceWorkspaceReporting:
    """Writes records to acme.datahub.v1.WorkspaceReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_reporting_service_pb2_grpc.WorkspaceReportingServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorConsentRecordSourceRecord) -> None:
        await self.stub.GenerateWorkspaceReport(
            datahub_v1_workspace_reporting_service_pb2.GenerateWorkspaceReportRequest(
                details=datahub_v1_workspace_reporting_service_pb2.GenerateWorkspaceReportRequest.Details(
                    format=record.kind,
                ),
            ),
            timeout=10,
        )


class MirrorConsentRecordSourceRegisteredModelReporting:
    """Sends records to acme.modelregistry.v1.RegisteredModelReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_reporting_service_pb2_grpc.RegisteredModelReportingServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: MirrorConsentRecordSourceRecord) -> None:
        await self.stub.GenerateRegisteredModelReport(
            modelregistry_v1_registered_model_reporting_service_pb2.GenerateRegisteredModelReportRequest(
                reason=record.status,
                details=modelregistry_v1_registered_model_reporting_service_pb2.GenerateRegisteredModelReportRequest.Details(
                    cron=record.source,
                ),
            ),
            timeout=10,
        )


class MirrorConsentRecordSourceShipmentQuery:
    """Passes records to acme.shipping.v1.ShipmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shipping_v1_shipment_query_service_pb2_grpc.ShipmentQueryServiceStub(channel)

    async def apply(self, record: MirrorConsentRecordSourceRecord) -> None:
        await self.stub.SummarizeShipments(
            shipping_v1_shipment_query_service_pb2.SummarizeShipmentsRequest(
                details=shipping_v1_shipment_query_service_pb2.SummarizeShipmentsRequest.Details(cron=record.status),
                reason=record.source,
            ),
            timeout=10,
        )


class MirrorConsentRecordSourceMediaAssetCalculation:
    """Passes records to acme.media.v1.MediaAssetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorConsentRecordSourceRecord) -> None:
        await self.stub.CalculateMediaAsset(
            media_v1_media_asset_calculation_service_pb2.CalculateMediaAssetRequest(
                media_asset=media_v1_media_pb2.MediaAsset(media_asset_id=record.status),
            ),
            timeout=10,
        )


class MirrorConsentRecordSourceLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: MirrorConsentRecordSourceRecord) -> None:
        log.info("no sink for record %s", record.source)


async def mirror_consent_record_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.ConsentRecordApprovalService/RejectConsentRecord and hands what it keeps to the sink
    of its kind.
    """
    origin = customers_v1_consent_record_approval_service_pb2_grpc.ConsentRecordApprovalServiceStub(channel)
    got = await origin.RejectConsentRecord(
        customers_v1_consent_record_approval_service_pb2.RejectConsentRecordRequest(consent_record_id="main-mirror-consent-record-source"),
        timeout=10,
    )
    item = MirrorConsentRecordSourceRecord(
        source=normalize(got.consent_record.source),
        kind=normalize(got.consent_record.kind),
        status=got.result.status,
    )
    await deliver_mirror_consent_record_source(channel, "registered-model-reporting", item)


async def deliver_mirror_consent_record_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorConsentRecordSourceRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: MirrorConsentRecordSourceDestination
    match kind:
        case "workspace-reporting":
            sink = MirrorConsentRecordSourceWorkspaceReporting(channel)
        case "registered-model-reporting":
            sink = MirrorConsentRecordSourceRegisteredModelReporting(channel)
        case "shipment-query":
            sink = MirrorConsentRecordSourceShipmentQuery(channel)
        case "media-asset-calculation":
            sink = MirrorConsentRecordSourceMediaAssetCalculation(channel)
        case _:
            sink = MirrorConsentRecordSourceLogOnly()
    await sink.apply(record)
