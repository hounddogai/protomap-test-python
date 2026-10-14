"""Hand off rate limits status: reads acme.ratelimiting.v1.RateLimitService/ListRateLimits and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.lineage.v1 import impact_validation_service_pb2 as lineage_v1_impact_validation_service_pb2
from acme.lineage.v1 import impact_validation_service_pb2_grpc as lineage_v1_impact_validation_service_pb2_grpc
from acme.modelregistry.v1 import (
    model_version_approval_service_pb2 as modelregistry_v1_model_version_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_approval_service_pb2_grpc as modelregistry_v1_model_version_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_workflow_service_pb2 as pipelines_v1_pipeline_workflow_service_pb2
from acme.pipelines.v1 import pipeline_workflow_service_pb2_grpc as pipelines_v1_pipeline_workflow_service_pb2_grpc
from acme.ratelimiting.v1 import rate_limit_service_pb2 as ratelimiting_v1_rate_limit_service_pb2
from acme.ratelimiting.v1 import rate_limit_service_pb2_grpc as ratelimiting_v1_rate_limit_service_pb2_grpc


@dataclass(frozen=True)
class HandOffRateLimitsStatusRecord:
    """What hand_off_rate_limits_status keeps of each ListRateLimits response."""

    status: str
    message: str


class HandOffRateLimitsStatusWriter(Protocol):
    """Where hand_off_rate_limits_status hands each record."""

    async def deliver(self, record: HandOffRateLimitsStatusRecord) -> None: ...


class HandOffRateLimitsStatusModelVersionApproval:
    """Hands records to acme.modelregistry.v1.ModelVersionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_approval_service_pb2_grpc.ModelVersionApprovalServiceStub(channel)

    async def deliver(self, record: HandOffRateLimitsStatusRecord) -> None:
        await self.stub.GetModelVersionApprovalStatus(
            modelregistry_v1_model_version_approval_service_pb2.GetModelVersionApprovalStatusRequest(
                model_version_id=record.status,
            ),
            timeout=30,
        )


class HandOffRateLimitsStatusPipelineWorkflow:
    """Sends records to acme.pipelines.v1.PipelineWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_workflow_service_pb2_grpc.PipelineWorkflowServiceStub(channel)

    async def deliver(self, record: HandOffRateLimitsStatusRecord) -> None:
        await self.stub.RetryPipelineWorkflow(
            pipelines_v1_pipeline_workflow_service_pb2.RetryPipelineWorkflowRequest(
                details=pipelines_v1_pipeline_workflow_service_pb2.RetryPipelineWorkflowRequest.Details(
                    step=record.message,
                    initiated_by=record.status,
                ),
            ),
            timeout=30,
        )


class HandOffRateLimitsStatusImpactValidation:
    """Hands records to acme.lineage.v1.ImpactValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_validation_service_pb2_grpc.ImpactValidationServiceStub(channel)

    async def deliver(self, record: HandOffRateLimitsStatusRecord) -> None:
        await self.stub.NormalizeImpact(
            lineage_v1_impact_validation_service_pb2.NormalizeImpactRequest(
                details=lineage_v1_impact_validation_service_pb2.NormalizeImpactRequest.Details(locale=record.message),
                reason=record.status,
            ),
            timeout=30,
        )


async def hand_off_rate_limits_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.ratelimiting.v1.RateLimitService/ListRateLimits and hands what it keeps to the sink of its kind."""
    upstream = ratelimiting_v1_rate_limit_service_pb2_grpc.RateLimitServiceStub(channel)
    got = await upstream.ListRateLimits(
        ratelimiting_v1_rate_limit_service_pb2.ListRateLimitsRequest(order_by="live-hand-off-rate-limits-status"),
        timeout=30,
    )
    entry = HandOffRateLimitsStatusRecord(
        status=got.result.status,
        message=got.result.message,
    )
    sinks: dict[str, HandOffRateLimitsStatusWriter] = {
        "model-version-approval": HandOffRateLimitsStatusModelVersionApproval(channel),
        "pipeline-workflow": HandOffRateLimitsStatusPipelineWorkflow(channel),
        "impact-validation": HandOffRateLimitsStatusImpactValidation(channel),
    }
    for kind, sink in sinks.items():
        if kind != "pipeline-workflow":
            continue
        await sink.deliver(entry)
