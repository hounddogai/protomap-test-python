"""Carry feature view report code: reads acme.featurestore.v1.FeatureViewReportingService/ShareFeatureViewReport and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import entity_approval_service_pb2 as featurestore_v1_entity_approval_service_pb2
from acme.featurestore.v1 import entity_approval_service_pb2_grpc as featurestore_v1_entity_approval_service_pb2_grpc
from acme.featurestore.v1 import entity_workflow_service_pb2 as featurestore_v1_entity_workflow_service_pb2
from acme.featurestore.v1 import entity_workflow_service_pb2_grpc as featurestore_v1_entity_workflow_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2 as featurestore_v1_feature_view_reporting_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2_grpc as featurestore_v1_feature_view_reporting_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_validation_service_pb2 as pipelines_v1_pipeline_step_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_validation_service_pb2_grpc as pipelines_v1_pipeline_step_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryFeatureViewReportCodeRecord:
    """What carry_feature_view_report_code keeps of each ShareFeatureViewReport response."""

    code: str
    feature_view_id: str
    message: str


class CarryFeatureViewReportCodeWriter(Protocol):
    """Where carry_feature_view_report_code hands each record."""

    async def forward(self, record: CarryFeatureViewReportCodeRecord) -> None: ...


class CarryFeatureViewReportCodeEntityWorkflow:
    """Writes records to acme.featurestore.v1.EntityWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_workflow_service_pb2_grpc.EntityWorkflowServiceStub(channel)

    async def forward(self, record: CarryFeatureViewReportCodeRecord) -> None:
        await self.stub.AdvanceEntityWorkflow(
            featurestore_v1_entity_workflow_service_pb2.AdvanceEntityWorkflowRequest(
                entity_id=record.feature_view_id,
            ),
            timeout=10,
        )


class CarryFeatureViewReportCodePipelineStepValidation:
    """Passes records to acme.pipelines.v1.PipelineStepValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_validation_service_pb2_grpc.PipelineStepValidationServiceStub(channel)

    async def forward(self, record: CarryFeatureViewReportCodeRecord) -> None:
        await self.stub.GetPipelineStepRules(
            pipelines_v1_pipeline_step_validation_service_pb2.GetPipelineStepRulesRequest(
                pipeline_step_id=record.code,
            ),
            timeout=10,
        )


class CarryFeatureViewReportCodeEntityApproval:
    """Hands records to acme.featurestore.v1.EntityApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_approval_service_pb2_grpc.EntityApprovalServiceStub(channel)

    async def forward(self, record: CarryFeatureViewReportCodeRecord) -> None:
        await self.stub.ApproveEntity(
            featurestore_v1_entity_approval_service_pb2.ApproveEntityRequest(
                details=featurestore_v1_entity_approval_service_pb2.ApproveEntityRequest.Details(
                    approver_email=record.feature_view_id,
                ),
                entity_id=record.message,
                reason=record.code,
            ),
            timeout=10,
        )


class CarryFeatureViewReportCodeLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: CarryFeatureViewReportCodeRecord) -> None:
        log.info("no sink for record %s", record.code)


async def carry_feature_view_report_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewReportingService/ShareFeatureViewReport and hands what it keeps to the
    sink of its kind.
    """
    reader = featurestore_v1_feature_view_reporting_service_pb2_grpc.FeatureViewReportingServiceStub(channel)
    response = await reader.ShareFeatureViewReport(
        featurestore_v1_feature_view_reporting_service_pb2.ShareFeatureViewReportRequest(reason="current-carry-feature-view-report-code"),
        timeout=10,
    )
    item = CarryFeatureViewReportCodeRecord(
        code=response.feature_view.code,
        feature_view_id=normalize(response.feature_view.feature_view_id),
        message=response.outcome.message,
    )
    await deliver_carry_feature_view_report_code(channel, "entity-approval", item)


async def deliver_carry_feature_view_report_code(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryFeatureViewReportCodeRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: CarryFeatureViewReportCodeWriter = CarryFeatureViewReportCodeLogOnly()
    if kind == "entity-workflow":
        sink = CarryFeatureViewReportCodeEntityWorkflow(channel)
    elif kind == "pipeline-step-validation":
        sink = CarryFeatureViewReportCodePipelineStepValidation(channel)
    elif kind == "entity-approval":
        sink = CarryFeatureViewReportCodeEntityApproval(channel)
    await sink.forward(record)
