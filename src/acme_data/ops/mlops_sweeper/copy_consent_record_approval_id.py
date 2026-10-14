"""Copy consent record approval id: reads
acme.customers.v1.ConsentRecordApprovalService/CommentConsentRecordApproval and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_approval_service_pb2 as customers_v1_consent_record_approval_service_pb2
from acme.customers.v1 import (
    consent_record_approval_service_pb2_grpc as customers_v1_consent_record_approval_service_pb2_grpc,
)
from acme.lineage.v1 import impact_workflow_service_pb2 as lineage_v1_impact_workflow_service_pb2
from acme.lineage.v1 import impact_workflow_service_pb2_grpc as lineage_v1_impact_workflow_service_pb2_grpc
from acme.pipelines.v1 import pipeline_calculation_service_pb2 as pipelines_v1_pipeline_calculation_service_pb2
from acme.pipelines.v1 import (
    pipeline_calculation_service_pb2_grpc as pipelines_v1_pipeline_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyConsentRecordApprovalIdRecord:
    """What copy_consent_record_approval_id keeps of each CommentConsentRecordApproval response."""

    consent_record_id: str
    status: str


class CopyConsentRecordApprovalIdTarget(Protocol):
    """Where copy_consent_record_approval_id hands each record."""

    async def apply(self, record: CopyConsentRecordApprovalIdRecord) -> None: ...


class CopyConsentRecordApprovalIdPipelineCalculation:
    """Writes records to acme.pipelines.v1.PipelineCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_calculation_service_pb2_grpc.PipelineCalculationServiceStub(channel)

    async def apply(self, record: CopyConsentRecordApprovalIdRecord) -> None:
        await self.stub.GetPipelineRates(
            pipelines_v1_pipeline_calculation_service_pb2.GetPipelineRatesRequest(
                pipeline_id=record.consent_record_id,
            ),
            timeout=15,
        )


class CopyConsentRecordApprovalIdImpactWorkflow:
    """Hands records to acme.lineage.v1.ImpactWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_workflow_service_pb2_grpc.ImpactWorkflowServiceStub(channel)

    @retry_transient
    async def apply(self, record: CopyConsentRecordApprovalIdRecord) -> None:
        await self.stub.InspectImpactWorkflow(
            lineage_v1_impact_workflow_service_pb2.InspectImpactWorkflowRequest(
                impact_id=record.consent_record_id,
            ),
            timeout=15,
        )


async def copy_consent_record_approval_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.ConsentRecordApprovalService/CommentConsentRecordApproval and hands what it keeps to
    the sink of its kind.
    """
    upstream = customers_v1_consent_record_approval_service_pb2_grpc.ConsentRecordApprovalServiceStub(channel)
    reply = await upstream.CommentConsentRecordApproval(
        customers_v1_consent_record_approval_service_pb2.CommentConsentRecordApprovalRequest(reason="nightly-copy-consent-record-approval-id"),
        timeout=15,
    )
    entry = CopyConsentRecordApprovalIdRecord(
        consent_record_id=reply.consent_record.consent_record_id,
        status=reply.outcome.status,
    )
    sinks: list[CopyConsentRecordApprovalIdTarget] = [
        CopyConsentRecordApprovalIdPipelineCalculation(channel),
        CopyConsentRecordApprovalIdImpactWorkflow(channel),
    ]
    await sinks[0].apply(entry)
