"""Propagate entity status: reads acme.featurestore.v1.EntityLifecycleService/RenewEntity and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_validation_service_pb2 as datasets_v1_dataset_validation_service_pb2
from acme.datasets.v1 import dataset_validation_service_pb2_grpc as datasets_v1_dataset_validation_service_pb2_grpc
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.featurestore.v1 import entity_lifecycle_service_pb2 as featurestore_v1_entity_lifecycle_service_pb2
from acme.featurestore.v1 import entity_lifecycle_service_pb2_grpc as featurestore_v1_entity_lifecycle_service_pb2_grpc
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2 as modelregistry_v1_registered_model_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2_grpc as modelregistry_v1_registered_model_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_validation_service_pb2 as pipelines_v1_pipeline_step_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_validation_service_pb2_grpc as pipelines_v1_pipeline_step_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PropagateEntityStatusRecord:
    """What propagate_entity_status keeps of each RenewEntity response."""

    status: str
    message: str
    outcome_status: str
    reference_id: str


class PropagateEntityStatusDestination(Protocol):
    """Where propagate_entity_status hands each record."""

    async def push(self, record: PropagateEntityStatusRecord) -> None: ...


class PropagateEntityStatusPipelineStepValidation:
    """Hands records to acme.pipelines.v1.PipelineStepValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_validation_service_pb2_grpc.PipelineStepValidationServiceStub(channel)

    async def push(self, record: PropagateEntityStatusRecord) -> None:
        await self.stub.LintPipelineSteps(
            pipelines_v1_pipeline_step_validation_service_pb2.LintPipelineStepsRequest(
                pipeline_step=pipelines_v1_pipelines_pb2.PipelineStep(pipeline_step_id=record.outcome_status),
            ),
            timeout=10,
        )


class PropagateEntityStatusDatasetValidation:
    """Writes records to acme.datasets.v1.DatasetValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_validation_service_pb2_grpc.DatasetValidationServiceStub(channel)

    async def push(self, record: PropagateEntityStatusRecord) -> None:
        await self.stub.ValidateDataset(
            datasets_v1_dataset_validation_service_pb2.ValidateDatasetRequest(
                dataset=datasets_v1_datasets_pb2.Dataset(
                    name=record.status,
                    code=record.message,
                    dataset_id=record.outcome_status,
                ),
            ),
            timeout=10,
        )


class PropagateEntityStatusRegisteredModelApproval:
    """Sends records to acme.modelregistry.v1.RegisteredModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_approval_service_pb2_grpc.RegisteredModelApprovalServiceStub(
            channel,
        )

    async def push(self, record: PropagateEntityStatusRecord) -> None:
        await self.stub.ApproveRegisteredModel(
            modelregistry_v1_registered_model_approval_service_pb2.ApproveRegisteredModelRequest(
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(
                    registered_model_id=record.reference_id,
                    name=record.outcome_status,
                ),
                details=modelregistry_v1_registered_model_approval_service_pb2.ApproveRegisteredModelRequest.Details(
                    approver_email=record.status,
                ),
            ),
            timeout=10,
        )


class PropagateEntityStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: PropagateEntityStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def propagate_entity_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.EntityLifecycleService/RenewEntity and hands what it keeps to the sink of its kind."""
    source = featurestore_v1_entity_lifecycle_service_pb2_grpc.EntityLifecycleServiceStub(channel)
    got = await source.RenewEntity(
        featurestore_v1_entity_lifecycle_service_pb2.RenewEntityRequest(reason="current-propagate-entity-status"),
        timeout=10,
    )
    record = PropagateEntityStatusRecord(
        status=got.result.status,
        message=normalize(got.outcome.message),
        outcome_status=got.outcome.status,
        reference_id=got.outcome.reference_id,
    )
    await dispatch_propagate_entity_status(channel, "dataset-validation", record)


async def dispatch_propagate_entity_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateEntityStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PropagateEntityStatusLogOnly().push
    if kind == "pipeline-step-validation":
        write = PropagateEntityStatusPipelineStepValidation(channel).push
    elif kind == "dataset-validation":
        write = PropagateEntityStatusDatasetValidation(channel).push
    elif kind == "registered-model-approval":
        write = PropagateEntityStatusRegisteredModelApproval(channel).push
    await write(record)
