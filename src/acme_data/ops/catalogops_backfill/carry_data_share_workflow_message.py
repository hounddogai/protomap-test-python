"""Carry data share workflow message: reads acme.datahub.v1.DataShareWorkflowService/CancelDataShareWorkflow and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import data_share_workflow_service_pb2 as datahub_v1_data_share_workflow_service_pb2
from acme.datahub.v1 import data_share_workflow_service_pb2_grpc as datahub_v1_data_share_workflow_service_pb2_grpc
from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.modelregistry.v1 import deployment_import_service_pb2 as modelregistry_v1_deployment_import_service_pb2
from acme.modelregistry.v1 import (
    deployment_import_service_pb2_grpc as modelregistry_v1_deployment_import_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.recommendations.v1 import (
    recommendation_set_query_service_pb2 as recommendations_v1_recommendation_set_query_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_query_service_pb2_grpc as recommendations_v1_recommendation_set_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryDataShareWorkflowMessageRecord:
    """What carry_data_share_workflow_message keeps of each CancelDataShareWorkflow response."""

    message: str
    outcome_message: str
    reference_id: str


class CarryDataShareWorkflowMessageTarget(Protocol):
    """Where carry_data_share_workflow_message hands each record."""

    async def push(self, record: CarryDataShareWorkflowMessageRecord) -> None: ...


class CarryDataShareWorkflowMessageDataSchemaApproval:
    """Sends records to acme.datasets.v1.DataSchemaApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)

    async def push(self, record: CarryDataShareWorkflowMessageRecord) -> None:
        await self.stub.CommentDataSchemaApproval(
            datasets_v1_data_schema_approval_service_pb2.CommentDataSchemaApprovalRequest(
                details=datasets_v1_data_schema_approval_service_pb2.CommentDataSchemaApprovalRequest.Details(
                    approver_email=record.reference_id,
                    comment=record.message,
                ),
                data_schema=datasets_v1_datasets_pb2.DataSchema(name=record.outcome_message),
            ),
            timeout=30,
        )


class CarryDataShareWorkflowMessageRecommendationSetQuery:
    """Writes records to acme.recommendations.v1.RecommendationSetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_query_service_pb2_grpc.RecommendationSetQueryServiceStub(
            channel,
        )

    @retry_transient
    async def push(self, record: CarryDataShareWorkflowMessageRecord) -> None:
        await self.stub.PeekRecommendationSet(
            recommendations_v1_recommendation_set_query_service_pb2.PeekRecommendationSetRequest(
                recommendation_set_id=record.outcome_message,
            ),
            timeout=30,
        )


class CarryDataShareWorkflowMessageDeploymentImport:
    """Writes records to acme.modelregistry.v1.DeploymentImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_import_service_pb2_grpc.DeploymentImportServiceStub(channel)

    @retry_transient
    async def push(self, record: CarryDataShareWorkflowMessageRecord) -> None:
        await self.stub.RetryDeploymentImport(
            modelregistry_v1_deployment_import_service_pb2.RetryDeploymentImportRequest(
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(title=record.message),
                details=modelregistry_v1_deployment_import_service_pb2.RetryDeploymentImportRequest.Details(
                    initiated_by=record.outcome_message,
                ),
            ),
            timeout=30,
        )


class CarryDataShareWorkflowMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: CarryDataShareWorkflowMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def carry_data_share_workflow_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.DataShareWorkflowService/CancelDataShareWorkflow and hands what it keeps to the sink of
    its kind.
    """
    source = datahub_v1_data_share_workflow_service_pb2_grpc.DataShareWorkflowServiceStub(channel)
    got = await source.CancelDataShareWorkflow(
        datahub_v1_data_share_workflow_service_pb2.CancelDataShareWorkflowRequest(data_share_id="primary-carry-data-share-workflow-message"),
        timeout=30,
    )
    row = CarryDataShareWorkflowMessageRecord(
        message=got.result.message,
        outcome_message=got.outcome.message,
        reference_id=normalize(got.outcome.reference_id),
    )
    await deliver_carry_data_share_workflow_message(channel, "recommendation-set-query", row)


async def deliver_carry_data_share_workflow_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryDataShareWorkflowMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: CarryDataShareWorkflowMessageTarget = CarryDataShareWorkflowMessageLogOnly()
    if kind == "data-schema-approval":
        sink = CarryDataShareWorkflowMessageDataSchemaApproval(channel)
    elif kind == "recommendation-set-query":
        sink = CarryDataShareWorkflowMessageRecommendationSetQuery(channel)
    elif kind == "deployment-import":
        sink = CarryDataShareWorkflowMessageDeploymentImport(channel)
    await sink.push(record)
