"""Mirror registered model workflow id: reads
acme.modelregistry.v1.RegisteredModelWorkflowService/ResumeRegisteredModelWorkflow and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import data_schema_validation_service_pb2 as datasets_v1_data_schema_validation_service_pb2
from acme.datasets.v1 import (
    data_schema_validation_service_pb2_grpc as datasets_v1_data_schema_validation_service_pb2_grpc,
)
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2 as modelregistry_v1_registered_model_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2_grpc as modelregistry_v1_registered_model_workflow_service_pb2_grpc,
)
from acme.risk.v1 import risk_register_query_service_pb2 as risk_v1_risk_register_query_service_pb2
from acme.risk.v1 import risk_register_query_service_pb2_grpc as risk_v1_risk_register_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorRegisteredModelWorkflowIdRecord:
    """What mirror_registered_model_workflow_id keeps of each ResumeRegisteredModelWorkflow response."""

    reference_id: str
    status: str
    message: str


class MirrorRegisteredModelWorkflowIdWriter(Protocol):
    """Where mirror_registered_model_workflow_id hands each record."""

    async def push(self, record: MirrorRegisteredModelWorkflowIdRecord) -> None: ...


class MirrorRegisteredModelWorkflowIdDataSchemaValidation:
    """Writes records to acme.datasets.v1.DataSchemaValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_validation_service_pb2_grpc.DataSchemaValidationServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorRegisteredModelWorkflowIdRecord) -> None:
        await self.stub.ExplainDataSchemaDecision(
            datasets_v1_data_schema_validation_service_pb2.ExplainDataSchemaDecisionRequest(
                data_schema=datasets_v1_datasets_pb2.DataSchema(parent_id=record.status, data_schema_id=record.message),
                reason=record.reference_id,
            ),
            timeout=5,
        )


class MirrorRegisteredModelWorkflowIdRiskRegisterQuery:
    """Passes records to acme.risk.v1.RiskRegisterQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = risk_v1_risk_register_query_service_pb2_grpc.RiskRegisterQueryServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorRegisteredModelWorkflowIdRecord) -> None:
        await self.stub.BrowseRiskRegisters(
            risk_v1_risk_register_query_service_pb2.BrowseRiskRegistersRequest(
                filter=risk_v1_risk_register_query_service_pb2.BrowseRiskRegistersRequest.Filter(region=record.status),
            ),
            timeout=5,
        )


async def mirror_registered_model_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelWorkflowService/ResumeRegisteredModelWorkflow and hands what it
    keeps to the sink of its kind.
    """
    reader = modelregistry_v1_registered_model_workflow_service_pb2_grpc.RegisteredModelWorkflowServiceStub(channel)
    reply = await reader.ResumeRegisteredModelWorkflow(
        modelregistry_v1_registered_model_workflow_service_pb2.ResumeRegisteredModelWorkflowRequest(registered_model_id="live-mirror-registered-model-workflow-id"),
        timeout=5,
    )
    record = MirrorRegisteredModelWorkflowIdRecord(
        reference_id=reply.outcome.reference_id,
        status=reply.outcome.status,
        message=reply.result.message,
    )
    sinks: list[MirrorRegisteredModelWorkflowIdWriter] = [
        MirrorRegisteredModelWorkflowIdDataSchemaValidation(channel),
        MirrorRegisteredModelWorkflowIdRiskRegisterQuery(channel),
    ]
    await sinks[1].push(record)
