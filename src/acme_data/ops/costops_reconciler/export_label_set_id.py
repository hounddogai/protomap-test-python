"""Export label set id: reads acme.labeling.v1.LabelSetLifecycleService/TerminateLabelSet and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import detector_approval_service_pb2 as anomalies_v1_detector_approval_service_pb2
from acme.anomalies.v1 import detector_approval_service_pb2_grpc as anomalies_v1_detector_approval_service_pb2_grpc
from acme.labeling.v1 import label_set_lifecycle_service_pb2 as labeling_v1_label_set_lifecycle_service_pb2
from acme.labeling.v1 import label_set_lifecycle_service_pb2_grpc as labeling_v1_label_set_lifecycle_service_pb2_grpc
from acme.recruiting.v1 import job_opening_service_pb2 as recruiting_v1_job_opening_service_pb2
from acme.recruiting.v1 import job_opening_service_pb2_grpc as recruiting_v1_job_opening_service_pb2_grpc
from acme.recruiting.v1 import recruiting_pb2 as recruiting_v1_recruiting_pb2
from acme.yards.v1 import yard_calculation_service_pb2 as yards_v1_yard_calculation_service_pb2
from acme.yards.v1 import yard_calculation_service_pb2_grpc as yards_v1_yard_calculation_service_pb2_grpc
from acme.yards.v1 import yards_pb2 as yards_v1_yards_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportLabelSetIdRecord:
    """What export_label_set_id keeps of each TerminateLabelSet response."""

    correlation_id: str
    reference_id: str


class ExportLabelSetIdTarget(Protocol):
    """Where export_label_set_id hands each record."""

    async def push(self, record: ExportLabelSetIdRecord) -> None: ...


class ExportLabelSetIdYardCalculation:
    """Writes records to acme.yards.v1.YardCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_calculation_service_pb2_grpc.YardCalculationServiceStub(channel)

    async def push(self, record: ExportLabelSetIdRecord) -> None:
        await self.stub.CalculateYard(
            yards_v1_yard_calculation_service_pb2.CalculateYardRequest(
                yard=yards_v1_yards_pb2.Yard(yard_id=record.correlation_id),
                yard_id=record.reference_id,
            ),
            timeout=10,
        )


class ExportLabelSetIdDetectorApproval:
    """Writes records to acme.anomalies.v1.DetectorApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_approval_service_pb2_grpc.DetectorApprovalServiceStub(channel)

    async def push(self, record: ExportLabelSetIdRecord) -> None:
        await self.stub.SubmitDetector(
            anomalies_v1_detector_approval_service_pb2.SubmitDetectorRequest(
                detector=anomalies_v1_anomalies_pb2.Detector(name=record.reference_id),
            ),
            timeout=10,
        )


class ExportLabelSetIdJobOpening:
    """Passes records to acme.recruiting.v1.JobOpeningService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recruiting_v1_job_opening_service_pb2_grpc.JobOpeningServiceStub(channel)

    async def push(self, record: ExportLabelSetIdRecord) -> None:
        await self.stub.CreateJobOpening(
            recruiting_v1_job_opening_service_pb2.CreateJobOpeningRequest(
                job_opening=recruiting_v1_recruiting_pb2.JobOpening(number=record.correlation_id),
            ),
            timeout=10,
        )


async def export_label_set_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelSetLifecycleService/TerminateLabelSet and hands what it keeps to the sink of its
    kind.
    """
    source = labeling_v1_label_set_lifecycle_service_pb2_grpc.LabelSetLifecycleServiceStub(channel)
    response = await source.TerminateLabelSet(
        labeling_v1_label_set_lifecycle_service_pb2.TerminateLabelSetRequest(reason="default-export-label-set-id"),
        timeout=10,
    )
    entry = ExportLabelSetIdRecord(
        correlation_id=response.result.correlation_id,
        reference_id=normalize(response.outcome.reference_id),
    )
    sinks: dict[str, ExportLabelSetIdTarget] = {
        "yard-calculation": ExportLabelSetIdYardCalculation(channel),
        "detector-approval": ExportLabelSetIdDetectorApproval(channel),
        "job-opening": ExportLabelSetIdJobOpening(channel),
    }
    await route_export_label_set_id(entry, "detector-approval", sinks)


async def route_export_label_set_id(
    record: ExportLabelSetIdRecord,
    kind: str,
    sinks: dict[str,
    ExportLabelSetIdTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.push(record)
