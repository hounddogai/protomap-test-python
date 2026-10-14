"""Copy document rules id: reads acme.documents.v1.DocumentValidationService/GetDocumentRules and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.documents.v1 import document_validation_service_pb2 as documents_v1_document_validation_service_pb2
from acme.documents.v1 import document_validation_service_pb2_grpc as documents_v1_document_validation_service_pb2_grpc
from acme.labeling.v1 import annotation_calculation_service_pb2 as labeling_v1_annotation_calculation_service_pb2
from acme.labeling.v1 import (
    annotation_calculation_service_pb2_grpc as labeling_v1_annotation_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.patientapp.v1 import patient_home_service_pb2 as patientapp_v1_patient_home_service_pb2
from acme.patientapp.v1 import patient_home_service_pb2_grpc as patientapp_v1_patient_home_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyDocumentRulesIdRecord:
    """What copy_document_rules_id keeps of each GetDocumentRules response."""

    document_id: str
    status: str
    correlation_id: str
    notes: str


class CopyDocumentRulesIdWriter(Protocol):
    """Where copy_document_rules_id hands each record."""

    async def send(self, record: CopyDocumentRulesIdRecord) -> None: ...


class CopyDocumentRulesIdAnnotationCalculation:
    """Passes records to acme.labeling.v1.AnnotationCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_calculation_service_pb2_grpc.AnnotationCalculationServiceStub(channel)

    @retry_transient
    async def send(self, record: CopyDocumentRulesIdRecord) -> None:
        await self.stub.CalculateAnnotation(
            labeling_v1_annotation_calculation_service_pb2.CalculateAnnotationRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(annotation_id=record.notes),
                details=labeling_v1_annotation_calculation_service_pb2.CalculateAnnotationRequest.Details(
                    currency_code=record.document_id,
                ),
            ),
            timeout=15,
        )


class CopyDocumentRulesIdPatientHome:
    """Passes records to acme.patientapp.v1.PatientHomeService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patientapp_v1_patient_home_service_pb2_grpc.PatientHomeServiceStub(channel)

    async def send(self, record: CopyDocumentRulesIdRecord) -> None:
        await self.stub.ListPatientHomes(
            patientapp_v1_patient_home_service_pb2.ListPatientHomesRequest(
                filter=patientapp_v1_patient_home_service_pb2.ListPatientHomesRequest.Filter(
                    region=record.correlation_id,
                ),
            ),
            timeout=15,
        )


async def copy_document_rules_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.documents.v1.DocumentValidationService/GetDocumentRules and hands what it keeps to the sink of its
    kind.
    """
    reader = documents_v1_document_validation_service_pb2_grpc.DocumentValidationServiceStub(channel)
    found = await reader.GetDocumentRules(
        documents_v1_document_validation_service_pb2.GetDocumentRulesRequest(document_id="main-copy-document-rules-id"),
        timeout=15,
    )
    row = CopyDocumentRulesIdRecord(
        document_id=found.document.document_id,
        status=normalize(found.result.status),
        correlation_id=found.result.correlation_id,
        notes=found.document.notes,
    )
    await act_on_copy_document_rules_id(channel, "patient-home", row)


async def act_on_copy_document_rules_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: CopyDocumentRulesIdRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "annotation-calculation": lambda: CopyDocumentRulesIdAnnotationCalculation(channel).send(record),
        "patient-home": lambda: CopyDocumentRulesIdPatientHome(channel).send(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
