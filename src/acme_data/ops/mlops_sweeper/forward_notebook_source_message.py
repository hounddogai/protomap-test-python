"""Forward notebook source message: reads acme.datahub.v1.NotebookIntegrationService/DisconnectNotebookSource and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import notebook_integration_service_pb2 as datahub_v1_notebook_integration_service_pb2
from acme.datahub.v1 import notebook_integration_service_pb2_grpc as datahub_v1_notebook_integration_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.labeling.v1 import labeling_task_calculation_service_pb2 as labeling_v1_labeling_task_calculation_service_pb2
from acme.labeling.v1 import (
    labeling_task_calculation_service_pb2_grpc as labeling_v1_labeling_task_calculation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2 as modelregistry_v1_deployment_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2_grpc as modelregistry_v1_deployment_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ForwardNotebookSourceMessageRecord:
    """What forward_notebook_source_message keeps of each DisconnectNotebookSource response."""

    message: str
    status: str
    correlation_id: str


class ForwardNotebookSourceMessageTarget(Protocol):
    """Where forward_notebook_source_message hands each record."""

    async def forward(self, record: ForwardNotebookSourceMessageRecord) -> None: ...


class ForwardNotebookSourceMessageLabelingTaskCalculation:
    """Hands records to acme.labeling.v1.LabelingTaskCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_calculation_service_pb2_grpc.LabelingTaskCalculationServiceStub(channel)

    async def forward(self, record: ForwardNotebookSourceMessageRecord) -> None:
        await self.stub.QuoteLabelingTask(
            labeling_v1_labeling_task_calculation_service_pb2.QuoteLabelingTaskRequest(
                labeling_task=labeling_v1_labeling_pb2.LabelingTask(subject=record.status),
            ),
            timeout=10,
        )


class ForwardNotebookSourceMessageDeploymentValidation:
    """Writes records to acme.modelregistry.v1.DeploymentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_validation_service_pb2_grpc.DeploymentValidationServiceStub(channel)

    async def forward(self, record: ForwardNotebookSourceMessageRecord) -> None:
        await self.stub.ValidateDeployment(
            modelregistry_v1_deployment_validation_service_pb2.ValidateDeploymentRequest(
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(title=record.message),
                reason=record.correlation_id,
            ),
            timeout=10,
        )


async def forward_notebook_source_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.NotebookIntegrationService/DisconnectNotebookSource and hands what it keeps to the sink
    of its kind.
    """
    reader = datahub_v1_notebook_integration_service_pb2_grpc.NotebookIntegrationServiceStub(channel)
    found = await reader.DisconnectNotebookSource(
        datahub_v1_notebook_integration_service_pb2.DisconnectNotebookSourceRequest(notebook_id="main-forward-notebook-source-message"),
        timeout=10,
    )
    item = ForwardNotebookSourceMessageRecord(
        message=normalize(found.result.message),
        status=found.outcome.status,
        correlation_id=found.result.correlation_id,
    )
    await act_on_forward_notebook_source_message(channel, "deployment-validation", item)


async def act_on_forward_notebook_source_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: ForwardNotebookSourceMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "labeling-task-calculation": lambda: ForwardNotebookSourceMessageLabelingTaskCalculation(channel).forward(record),
        "deployment-validation": lambda: ForwardNotebookSourceMessageDeploymentValidation(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
