"""Forward feature values uri: reads acme.featurestore.v1.FeatureValueQueryService/SummarizeFeatureValues and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_sync_service_pb2 as customers_v1_consent_record_sync_service_pb2
from acme.customers.v1 import consent_record_sync_service_pb2_grpc as customers_v1_consent_record_sync_service_pb2_grpc
from acme.featurestore.v1 import feature_value_query_service_pb2 as featurestore_v1_feature_value_query_service_pb2
from acme.featurestore.v1 import (
    feature_value_query_service_pb2_grpc as featurestore_v1_feature_value_query_service_pb2_grpc,
)
from acme.forms.v1 import form_service_pb2 as forms_v1_form_service_pb2
from acme.forms.v1 import form_service_pb2_grpc as forms_v1_form_service_pb2_grpc
from acme.patients.v1 import patient_query_service_pb2 as patients_v1_patient_query_service_pb2
from acme.patients.v1 import patient_query_service_pb2_grpc as patients_v1_patient_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ForwardFeatureValuesUriRecord:
    """What forward_feature_values_uri keeps of each SummarizeFeatureValues response."""

    download_uri: str
    report_id: str
    message: str


class ForwardFeatureValuesUriSink(Protocol):
    """Where forward_feature_values_uri hands each record."""

    async def push(self, record: ForwardFeatureValuesUriRecord) -> None: ...


class ForwardFeatureValuesUriConsentRecordSync:
    """Sends records to acme.customers.v1.ConsentRecordSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_sync_service_pb2_grpc.ConsentRecordSyncServiceStub(channel)

    @retry_transient
    async def push(self, record: ForwardFeatureValuesUriRecord) -> None:
        await self.stub.PullConsentRecords(
            customers_v1_consent_record_sync_service_pb2.PullConsentRecordsRequest(
                details=customers_v1_consent_record_sync_service_pb2.PullConsentRecordsRequest.Details(
                    peer_region=record.message,
                    cursor=record.download_uri,
                ),
            ),
            timeout=5,
        )


class ForwardFeatureValuesUriPatientQuery:
    """Hands records to acme.patients.v1.PatientQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_query_service_pb2_grpc.PatientQueryServiceStub(channel)

    async def push(self, record: ForwardFeatureValuesUriRecord) -> None:
        await self.stub.FindPatients(
            patients_v1_patient_query_service_pb2.FindPatientsRequest(
                filter=patients_v1_patient_query_service_pb2.FindPatientsRequest.Filter(
                    query=record.download_uri,
                    owner_id=record.report_id,
                ),
            ),
            timeout=5,
        )


class ForwardFeatureValuesUriForm:
    """Sends records to acme.forms.v1.FormService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forms_v1_form_service_pb2_grpc.FormServiceStub(channel)

    async def push(self, record: ForwardFeatureValuesUriRecord) -> None:
        await self.stub.DeleteForm(forms_v1_form_service_pb2.DeleteFormRequest(reason=record.message), timeout=5)


class ForwardFeatureValuesUriLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: ForwardFeatureValuesUriRecord) -> None:
        log.info("no sink for record %s", record.download_uri)


async def forward_feature_values_uri(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueQueryService/SummarizeFeatureValues and hands what it keeps to the
    sink of its kind.
    """
    source = featurestore_v1_feature_value_query_service_pb2_grpc.FeatureValueQueryServiceStub(channel)
    reply = await source.SummarizeFeatureValues(
        featurestore_v1_feature_value_query_service_pb2.SummarizeFeatureValuesRequest(feature_value_id="main-forward-feature-values-uri"),
        timeout=5,
    )
    row = ForwardFeatureValuesUriRecord(
        download_uri=normalize(reply.download_uri),
        report_id=reply.report_id,
        message=reply.result.message,
    )
    await deliver_forward_feature_values_uri(channel, "consent-record-sync", row)


async def deliver_forward_feature_values_uri(
    channel: grpc.aio.Channel,
    kind: str,
    record: ForwardFeatureValuesUriRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ForwardFeatureValuesUriSink
    match kind:
        case "consent-record-sync":
            sink = ForwardFeatureValuesUriConsentRecordSync(channel)
        case "patient-query":
            sink = ForwardFeatureValuesUriPatientQuery(channel)
        case "form":
            sink = ForwardFeatureValuesUriForm(channel)
        case _:
            sink = ForwardFeatureValuesUriLogOnly()
    await sink.push(record)
