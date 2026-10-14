"""Sync datasets id: reads acme.datasets.v1.DatasetQueryService/FindDatasets and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_service_pb2 as admissions_v1_admission_service_pb2
from acme.admissions.v1 import admission_service_pb2_grpc as admissions_v1_admission_service_pb2_grpc
from acme.datasets.v1 import dataset_query_service_pb2 as datasets_v1_dataset_query_service_pb2
from acme.datasets.v1 import dataset_query_service_pb2_grpc as datasets_v1_dataset_query_service_pb2_grpc
from acme.labeling.v1 import annotation_workflow_service_pb2 as labeling_v1_annotation_workflow_service_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2_grpc as labeling_v1_annotation_workflow_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2


@dataclass(frozen=True)
class SyncDatasetsIdRecord:
    """What sync_datasets_id keeps of each FindDatasets response."""

    correlation_id: str
    next_page_token: str
    status: str
    message: str


class SyncDatasetsIdWriter(Protocol):
    """Where sync_datasets_id hands each record."""

    async def send(self, record: SyncDatasetsIdRecord) -> None: ...


class SyncDatasetsIdAdmission:
    """Sends records to acme.admissions.v1.AdmissionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_service_pb2_grpc.AdmissionServiceStub(channel)

    async def send(self, record: SyncDatasetsIdRecord) -> None:
        await self.stub.GetAdmission(
            admissions_v1_admission_service_pb2.GetAdmissionRequest(
                admission_id=record.status,
            ),
            timeout=30,
        )


class SyncDatasetsIdAnnotationWorkflow:
    """Passes records to acme.labeling.v1.AnnotationWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_workflow_service_pb2_grpc.AnnotationWorkflowServiceStub(channel)

    async def send(self, record: SyncDatasetsIdRecord) -> None:
        await self.stub.RetryAnnotationWorkflow(
            labeling_v1_annotation_workflow_service_pb2.RetryAnnotationWorkflowRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(source=record.next_page_token),
            ),
            timeout=30,
        )


async def sync_datasets_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetQueryService/FindDatasets and hands what it keeps to the sink of its kind."""
    source = datasets_v1_dataset_query_service_pb2_grpc.DatasetQueryServiceStub(channel)
    found = await source.FindDatasets(
        datasets_v1_dataset_query_service_pb2.FindDatasetsRequest(order_by="main-sync-datasets-id"),
        timeout=30,
    )
    row = SyncDatasetsIdRecord(
        correlation_id=found.result.correlation_id,
        next_page_token=found.page_info.next_page_token,
        status=found.result.status,
        message=found.result.message,
    )
    sinks: list[SyncDatasetsIdWriter] = [
        SyncDatasetsIdAdmission(channel),
        SyncDatasetsIdAnnotationWorkflow(channel),
    ]
    await sinks[1].send(row)
