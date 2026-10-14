"""Sync pipeline run workflow id: reads acme.pipelines.v1.PipelineRunWorkflowService/RetryPipelineRunWorkflow and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.merchandising.v1 import collection_query_service_pb2 as merchandising_v1_collection_query_service_pb2
from acme.merchandising.v1 import (
    collection_query_service_pb2_grpc as merchandising_v1_collection_query_service_pb2_grpc,
)
from acme.patients.v1 import patient_calculation_service_pb2 as patients_v1_patient_calculation_service_pb2
from acme.patients.v1 import patient_calculation_service_pb2_grpc as patients_v1_patient_calculation_service_pb2_grpc
from acme.patients.v1 import patients_pb2 as patients_v1_patients_pb2
from acme.pipelines.v1 import pipeline_run_workflow_service_pb2 as pipelines_v1_pipeline_run_workflow_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_workflow_service_pb2_grpc as pipelines_v1_pipeline_run_workflow_service_pb2_grpc,
)


@dataclass(frozen=True)
class SyncPipelineRunWorkflowIdRecord:
    """What sync_pipeline_run_workflow_id keeps of each RetryPipelineRunWorkflow response."""

    pipeline_run_id: str
    subject: str
    reference_id: str


class SyncPipelineRunWorkflowIdTarget(Protocol):
    """Where sync_pipeline_run_workflow_id hands each record."""

    async def write(self, record: SyncPipelineRunWorkflowIdRecord) -> None: ...


class SyncPipelineRunWorkflowIdCollectionQuery:
    """Hands records to acme.merchandising.v1.CollectionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = merchandising_v1_collection_query_service_pb2_grpc.CollectionQueryServiceStub(channel)

    async def write(self, record: SyncPipelineRunWorkflowIdRecord) -> None:
        await self.stub.CountCollections(
            merchandising_v1_collection_query_service_pb2.CountCollectionsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.pipeline_run_id),
                filter=merchandising_v1_collection_query_service_pb2.CountCollectionsRequest.Filter(
                    region=record.subject,
                ),
            ),
            timeout=10,
        )


class SyncPipelineRunWorkflowIdPatientCalculation:
    """Hands records to acme.patients.v1.PatientCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_calculation_service_pb2_grpc.PatientCalculationServiceStub(channel)

    async def write(self, record: SyncPipelineRunWorkflowIdRecord) -> None:
        await self.stub.CalculatePatient(
            patients_v1_patient_calculation_service_pb2.CalculatePatientRequest(
                details=patients_v1_patient_calculation_service_pb2.CalculatePatientRequest.Details(
                    currency_code=record.pipeline_run_id,
                ),
                patient=patients_v1_patients_pb2.Patient(patient_id=record.subject),
                reason=record.reference_id,
            ),
            timeout=10,
        )


async def sync_pipeline_run_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunWorkflowService/RetryPipelineRunWorkflow and hands what it keeps to the
    sink of its kind.
    """
    origin = pipelines_v1_pipeline_run_workflow_service_pb2_grpc.PipelineRunWorkflowServiceStub(channel)
    found = await origin.RetryPipelineRunWorkflow(
        pipelines_v1_pipeline_run_workflow_service_pb2.RetryPipelineRunWorkflowRequest(reason="live-sync-pipeline-run-workflow-id"),
        timeout=10,
    )
    entry = SyncPipelineRunWorkflowIdRecord(
        pipeline_run_id=found.pipeline_run.pipeline_run_id,
        subject=found.pipeline_run.subject,
        reference_id=found.outcome.reference_id,
    )
    sinks: list[SyncPipelineRunWorkflowIdTarget] = [
        SyncPipelineRunWorkflowIdCollectionQuery(channel),
        SyncPipelineRunWorkflowIdPatientCalculation(channel),
    ]
    await sinks[0].write(entry)
