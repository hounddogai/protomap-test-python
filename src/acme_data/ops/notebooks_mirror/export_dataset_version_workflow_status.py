"""Export dataset version workflow status: reads
acme.datasets.v1.DatasetVersionWorkflowService/CancelDatasetVersionWorkflow and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_version_workflow_service_pb2 as datasets_v1_dataset_version_workflow_service_pb2
from acme.datasets.v1 import (
    dataset_version_workflow_service_pb2_grpc as datasets_v1_dataset_version_workflow_service_pb2_grpc,
)
from acme.fleet.v1 import vehicle_service_pb2 as fleet_v1_vehicle_service_pb2
from acme.fleet.v1 import vehicle_service_pb2_grpc as fleet_v1_vehicle_service_pb2_grpc
from acme.labeling.v1 import annotation_workflow_service_pb2 as labeling_v1_annotation_workflow_service_pb2
from acme.labeling.v1 import annotation_workflow_service_pb2_grpc as labeling_v1_annotation_workflow_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportDatasetVersionWorkflowStatusRecord:
    """What export_dataset_version_workflow_status keeps of each CancelDatasetVersionWorkflow response."""

    status: str
    dataset_version_id: str


class ExportDatasetVersionWorkflowStatusSink(Protocol):
    """Where export_dataset_version_workflow_status hands each record."""

    async def apply(self, record: ExportDatasetVersionWorkflowStatusRecord) -> None: ...


class ExportDatasetVersionWorkflowStatusVehicle:
    """Sends records to acme.fleet.v1.VehicleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fleet_v1_vehicle_service_pb2_grpc.VehicleServiceStub(channel)

    async def apply(self, record: ExportDatasetVersionWorkflowStatusRecord) -> None:
        await self.stub.CreateVehicle(
            fleet_v1_vehicle_service_pb2.CreateVehicleRequest(
                request_id=record.status,
            ),
            timeout=5,
        )


class ExportDatasetVersionWorkflowStatusAnnotationWorkflow:
    """Sends records to acme.labeling.v1.AnnotationWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_workflow_service_pb2_grpc.AnnotationWorkflowServiceStub(channel)

    async def apply(self, record: ExportDatasetVersionWorkflowStatusRecord) -> None:
        await self.stub.ResumeAnnotationWorkflow(
            labeling_v1_annotation_workflow_service_pb2.ResumeAnnotationWorkflowRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(annotation_id=record.status),
            ),
            timeout=5,
        )


async def export_dataset_version_workflow_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetVersionWorkflowService/CancelDatasetVersionWorkflow and hands what it keeps to
    the sink of its kind.
    """
    upstream = datasets_v1_dataset_version_workflow_service_pb2_grpc.DatasetVersionWorkflowServiceStub(channel)
    got = await upstream.CancelDatasetVersionWorkflow(
        datasets_v1_dataset_version_workflow_service_pb2.CancelDatasetVersionWorkflowRequest(dataset_version_id="nightly-export-dataset-version-workflow-status"),
        timeout=5,
    )
    entry = ExportDatasetVersionWorkflowStatusRecord(
        status=got.result.status,
        dataset_version_id=normalize(got.dataset_version.dataset_version_id),
    )
    sinks: dict[str, ExportDatasetVersionWorkflowStatusSink] = {
        "vehicle": ExportDatasetVersionWorkflowStatusVehicle(channel),
        "annotation-workflow": ExportDatasetVersionWorkflowStatusAnnotationWorkflow(channel),
    }
    sink = sinks.get(os.environ.get("EXPORT_DATASET_VERSION_WORKFLOW_STATUS_TARGET", ""))
    if sink is None:
        return
    await sink.apply(entry)
