"""Sync annotation approval source: reads acme.labeling.v1.AnnotationApprovalService/CommentAnnotationApproval and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.certificates.v1 import (
    certificate_calculation_service_pb2 as certificates_v1_certificate_calculation_service_pb2,
)
from acme.certificates.v1 import (
    certificate_calculation_service_pb2_grpc as certificates_v1_certificate_calculation_service_pb2_grpc,
)
from acme.certificates.v1 import certificates_pb2 as certificates_v1_certificates_pb2
from acme.concessions.v1 import concession_stand_query_service_pb2 as concessions_v1_concession_stand_query_service_pb2
from acme.concessions.v1 import (
    concession_stand_query_service_pb2_grpc as concessions_v1_concession_stand_query_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_approval_service_pb2 as labeling_v1_annotation_approval_service_pb2
from acme.labeling.v1 import annotation_approval_service_pb2_grpc as labeling_v1_annotation_approval_service_pb2_grpc
from acme.patients.v1 import patient_calculation_service_pb2 as patients_v1_patient_calculation_service_pb2
from acme.patients.v1 import patient_calculation_service_pb2_grpc as patients_v1_patient_calculation_service_pb2_grpc


@dataclass(frozen=True)
class SyncAnnotationApprovalSourceRecord:
    """What sync_annotation_approval_source keeps of each CommentAnnotationApproval response."""

    source: str
    annotation_id: str
    correlation_id: str


class SyncAnnotationApprovalSourceDestination(Protocol):
    """Where sync_annotation_approval_source hands each record."""

    async def push(self, record: SyncAnnotationApprovalSourceRecord) -> None: ...


class SyncAnnotationApprovalSourcePatientCalculation:
    """Writes records to acme.patients.v1.PatientCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_calculation_service_pb2_grpc.PatientCalculationServiceStub(channel)

    async def push(self, record: SyncAnnotationApprovalSourceRecord) -> None:
        await self.stub.GetPatientRates(
            patients_v1_patient_calculation_service_pb2.GetPatientRatesRequest(
                patient_id=record.annotation_id,
            ),
            timeout=5,
        )


class SyncAnnotationApprovalSourceCertificateCalculation:
    """Writes records to acme.certificates.v1.CertificateCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = certificates_v1_certificate_calculation_service_pb2_grpc.CertificateCalculationServiceStub(channel)

    async def push(self, record: SyncAnnotationApprovalSourceRecord) -> None:
        await self.stub.QuoteCertificate(
            certificates_v1_certificate_calculation_service_pb2.QuoteCertificateRequest(
                certificate=certificates_v1_certificates_pb2.Certificate(
                    certificate_id=record.correlation_id,
                    number=record.annotation_id,
                ),
            ),
            timeout=5,
        )


class SyncAnnotationApprovalSourceConcessionStandQuery:
    """Sends records to acme.concessions.v1.ConcessionStandQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = concessions_v1_concession_stand_query_service_pb2_grpc.ConcessionStandQueryServiceStub(channel)

    async def push(self, record: SyncAnnotationApprovalSourceRecord) -> None:
        await self.stub.PeekConcessionStand(
            concessions_v1_concession_stand_query_service_pb2.PeekConcessionStandRequest(
                concession_stand_id=record.source,
            ),
            timeout=5,
        )


async def sync_annotation_approval_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationApprovalService/CommentAnnotationApproval and hands what it keeps to the
    sink of its kind.
    """
    upstream = labeling_v1_annotation_approval_service_pb2_grpc.AnnotationApprovalServiceStub(channel)
    response = await upstream.CommentAnnotationApproval(
        labeling_v1_annotation_approval_service_pb2.CommentAnnotationApprovalRequest(annotation_id="default-sync-annotation-approval-source"),
        timeout=5,
    )
    entry = SyncAnnotationApprovalSourceRecord(
        source=response.annotation.source,
        annotation_id=response.annotation.annotation_id,
        correlation_id=response.annotation.correlation_id,
    )
    await act_on_sync_annotation_approval_source(channel, "concession-stand-query", entry)


async def act_on_sync_annotation_approval_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncAnnotationApprovalSourceRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "patient-calculation": lambda: SyncAnnotationApprovalSourcePatientCalculation(channel).push(record),
        "certificate-calculation": lambda: SyncAnnotationApprovalSourceCertificateCalculation(channel).push(record),
        "concession-stand-query": lambda: SyncAnnotationApprovalSourceConcessionStandQuery(channel).push(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
