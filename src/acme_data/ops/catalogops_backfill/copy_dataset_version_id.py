"""Copy dataset version id: reads acme.datasets.v1.DatasetVersionApprovalService/SubmitDatasetVersion and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_version_approval_service_pb2 as datasets_v1_dataset_version_approval_service_pb2
from acme.datasets.v1 import (
    dataset_version_approval_service_pb2_grpc as datasets_v1_dataset_version_approval_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_approval_service_pb2 as labeling_v1_annotation_approval_service_pb2
from acme.labeling.v1 import annotation_approval_service_pb2_grpc as labeling_v1_annotation_approval_service_pb2_grpc
from acme.labeling.v1 import annotation_lifecycle_service_pb2 as labeling_v1_annotation_lifecycle_service_pb2
from acme.labeling.v1 import annotation_lifecycle_service_pb2_grpc as labeling_v1_annotation_lifecycle_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.yards.v1 import yard_calculation_service_pb2 as yards_v1_yard_calculation_service_pb2
from acme.yards.v1 import yard_calculation_service_pb2_grpc as yards_v1_yard_calculation_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyDatasetVersionIdRecord:
    """What copy_dataset_version_id keeps of each SubmitDatasetVersion response."""

    correlation_id: str
    dataset_version_correlation_id: str
    kind: str
    status: str


class CopyDatasetVersionIdTarget(Protocol):
    """Where copy_dataset_version_id hands each record."""

    async def apply(self, record: CopyDatasetVersionIdRecord) -> None: ...


class CopyDatasetVersionIdYardCalculation:
    """Passes records to acme.yards.v1.YardCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_calculation_service_pb2_grpc.YardCalculationServiceStub(channel)

    @retry_transient
    async def apply(self, record: CopyDatasetVersionIdRecord) -> None:
        await self.stub.GetYardRates(
            yards_v1_yard_calculation_service_pb2.GetYardRatesRequest(
                yard_id=record.correlation_id,
            ),
            timeout=5,
        )


class CopyDatasetVersionIdAnnotationApproval:
    """Hands records to acme.labeling.v1.AnnotationApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_approval_service_pb2_grpc.AnnotationApprovalServiceStub(channel)

    async def apply(self, record: CopyDatasetVersionIdRecord) -> None:
        await self.stub.RecallAnnotation(
            labeling_v1_annotation_approval_service_pb2.RecallAnnotationRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(correlation_id=record.status),
            ),
            timeout=5,
        )


class CopyDatasetVersionIdAnnotationLifecycle:
    """Writes records to acme.labeling.v1.AnnotationLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_lifecycle_service_pb2_grpc.AnnotationLifecycleServiceStub(channel)

    async def apply(self, record: CopyDatasetVersionIdRecord) -> None:
        await self.stub.ExpireAnnotation(
            labeling_v1_annotation_lifecycle_service_pb2.ExpireAnnotationRequest(
                reason=record.status,
            ),
            timeout=5,
        )


async def copy_dataset_version_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetVersionApprovalService/SubmitDatasetVersion and hands what it keeps to the sink
    of its kind.
    """
    reader = datasets_v1_dataset_version_approval_service_pb2_grpc.DatasetVersionApprovalServiceStub(channel)
    found = await reader.SubmitDatasetVersion(
        datasets_v1_dataset_version_approval_service_pb2.SubmitDatasetVersionRequest(dataset_version_id="default-copy-dataset-version-id"),
        timeout=5,
    )
    record = CopyDatasetVersionIdRecord(
        correlation_id=found.result.correlation_id,
        dataset_version_correlation_id=found.dataset_version.correlation_id,
        kind=normalize(found.dataset_version.kind),
        status=found.result.status,
    )
    await act_on_copy_dataset_version_id(channel, "annotation-approval", record)


async def act_on_copy_dataset_version_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: CopyDatasetVersionIdRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "yard-calculation": lambda: CopyDatasetVersionIdYardCalculation(channel).apply(record),
        "annotation-approval": lambda: CopyDatasetVersionIdAnnotationApproval(channel).apply(record),
        "annotation-lifecycle": lambda: CopyDatasetVersionIdAnnotationLifecycle(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
