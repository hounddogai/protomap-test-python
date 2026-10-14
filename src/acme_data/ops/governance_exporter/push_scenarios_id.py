"""Push scenarios id: reads acme.forecasting.v1.ScenarioCalculationService/RecalculateScenarios and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.concessions.v1 import concession_stand_service_pb2 as concessions_v1_concession_stand_service_pb2
from acme.concessions.v1 import concession_stand_service_pb2_grpc as concessions_v1_concession_stand_service_pb2_grpc
from acme.forecasting.v1 import scenario_calculation_service_pb2 as forecasting_v1_scenario_calculation_service_pb2
from acme.forecasting.v1 import (
    scenario_calculation_service_pb2_grpc as forecasting_v1_scenario_calculation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2 as modelregistry_v1_registered_model_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2_grpc as modelregistry_v1_registered_model_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_workflow_service_pb2 as pipelines_v1_pipeline_workflow_service_pb2
from acme.pipelines.v1 import pipeline_workflow_service_pb2_grpc as pipelines_v1_pipeline_workflow_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushScenariosIdRecord:
    """What push_scenarios_id keeps of each RecalculateScenarios response."""

    correlation_id: str
    status: str
    message: str
    scenario_id: str


class PushScenariosIdTarget(Protocol):
    """Where push_scenarios_id hands each record."""

    async def deliver(self, record: PushScenariosIdRecord) -> None: ...


class PushScenariosIdRegisteredModelValidation:
    """Hands records to acme.modelregistry.v1.RegisteredModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_validation_service_pb2_grpc.RegisteredModelValidationServiceStub(
            channel,
        )

    @retry_transient
    async def deliver(self, record: PushScenariosIdRecord) -> None:
        await self.stub.ScoreRegisteredModel(
            modelregistry_v1_registered_model_validation_service_pb2.ScoreRegisteredModelRequest(
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(
                    registered_model_id=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class PushScenariosIdConcessionStand:
    """Passes records to acme.concessions.v1.ConcessionStandService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = concessions_v1_concession_stand_service_pb2_grpc.ConcessionStandServiceStub(channel)

    async def deliver(self, record: PushScenariosIdRecord) -> None:
        await self.stub.GetConcessionStand(
            concessions_v1_concession_stand_service_pb2.GetConcessionStandRequest(
                concession_stand_id=record.scenario_id,
            ),
            timeout=10,
        )


class PushScenariosIdPipelineWorkflow:
    """Writes records to acme.pipelines.v1.PipelineWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_workflow_service_pb2_grpc.PipelineWorkflowServiceStub(channel)

    async def deliver(self, record: PushScenariosIdRecord) -> None:
        await self.stub.RetryPipelineWorkflow(
            pipelines_v1_pipeline_workflow_service_pb2.RetryPipelineWorkflowRequest(
                details=pipelines_v1_pipeline_workflow_service_pb2.RetryPipelineWorkflowRequest.Details(
                    initiated_by=record.message,
                    step=record.scenario_id,
                ),
            ),
            timeout=10,
        )


class PushScenariosIdLineageEdgeApproval:
    """Hands records to acme.lineage.v1.LineageEdgeApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)

    @retry_transient
    async def deliver(self, record: PushScenariosIdRecord) -> None:
        await self.stub.RecallLineageEdge(
            lineage_v1_lineage_edge_approval_service_pb2.RecallLineageEdgeRequest(
                reason=record.scenario_id,
                details=lineage_v1_lineage_edge_approval_service_pb2.RecallLineageEdgeRequest.Details(
                    approver_email=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class PushScenariosIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: PushScenariosIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def push_scenarios_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ScenarioCalculationService/RecalculateScenarios and hands what it keeps to the sink
    of its kind.
    """
    upstream = forecasting_v1_scenario_calculation_service_pb2_grpc.ScenarioCalculationServiceStub(channel)
    found = await upstream.RecalculateScenarios(
        forecasting_v1_scenario_calculation_service_pb2.RecalculateScenariosRequest(scenario_id="current-push-scenarios-id"),
        timeout=10,
    )
    record = PushScenariosIdRecord(
        correlation_id=found.result.correlation_id,
        status=normalize(found.result.status),
        message=found.result.message,
        scenario_id=found.scenario.scenario_id,
    )
    await dispatch_push_scenarios_id(channel, "registered-model-validation", record)


async def dispatch_push_scenarios_id(channel: grpc.aio.Channel, kind: str, record: PushScenariosIdRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = PushScenariosIdLogOnly().deliver
    if kind == "registered-model-validation":
        write = PushScenariosIdRegisteredModelValidation(channel).deliver
    elif kind == "concession-stand":
        write = PushScenariosIdConcessionStand(channel).deliver
    elif kind == "pipeline-workflow":
        write = PushScenariosIdPipelineWorkflow(channel).deliver
    elif kind == "lineage-edge-approval":
        write = PushScenariosIdLineageEdgeApproval(channel).deliver
    await write(record)
