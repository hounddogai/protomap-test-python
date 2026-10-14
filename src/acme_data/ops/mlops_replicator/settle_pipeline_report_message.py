"""Settle pipeline report message: reads acme.pipelines.v1.PipelineReportingService/FetchPipelineReport and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.broadcasts.v1 import broadcast_query_service_pb2 as broadcasts_v1_broadcast_query_service_pb2
from acme.broadcasts.v1 import broadcast_query_service_pb2_grpc as broadcasts_v1_broadcast_query_service_pb2_grpc
from acme.lineage.v1 import impact_workflow_service_pb2 as lineage_v1_impact_workflow_service_pb2
from acme.lineage.v1 import impact_workflow_service_pb2_grpc as lineage_v1_impact_workflow_service_pb2_grpc
from acme.patients.v1 import patient_query_service_pb2 as patients_v1_patient_query_service_pb2
from acme.patients.v1 import patient_query_service_pb2_grpc as patients_v1_patient_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_reporting_service_pb2 as pipelines_v1_pipeline_reporting_service_pb2
from acme.pipelines.v1 import pipeline_reporting_service_pb2_grpc as pipelines_v1_pipeline_reporting_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettlePipelineReportMessageRecord:
    """What settle_pipeline_report_message keeps of each FetchPipelineReport response."""

    message: str
    title: str
    correlation_id: str
    pipeline_id: str


class SettlePipelineReportMessageTarget(Protocol):
    """Where settle_pipeline_report_message hands each record."""

    async def write(self, record: SettlePipelineReportMessageRecord) -> None: ...


class SettlePipelineReportMessageImpactWorkflow:
    """Passes records to acme.lineage.v1.ImpactWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_workflow_service_pb2_grpc.ImpactWorkflowServiceStub(channel)

    @retry_transient
    async def write(self, record: SettlePipelineReportMessageRecord) -> None:
        await self.stub.RetryImpactWorkflow(
            lineage_v1_impact_workflow_service_pb2.RetryImpactWorkflowRequest(
                details=lineage_v1_impact_workflow_service_pb2.RetryImpactWorkflowRequest.Details(step=record.message),
            ),
            timeout=5,
        )


class SettlePipelineReportMessagePatientQuery:
    """Hands records to acme.patients.v1.PatientQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_query_service_pb2_grpc.PatientQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: SettlePipelineReportMessageRecord) -> None:
        await self.stub.FindPatients(
            patients_v1_patient_query_service_pb2.FindPatientsRequest(
                filter=patients_v1_patient_query_service_pb2.FindPatientsRequest.Filter(
                    owner_id=record.correlation_id,
                    query=record.title,
                ),
            ),
            timeout=5,
        )


class SettlePipelineReportMessageBroadcastQuery:
    """Writes records to acme.broadcasts.v1.BroadcastQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = broadcasts_v1_broadcast_query_service_pb2_grpc.BroadcastQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: SettlePipelineReportMessageRecord) -> None:
        await self.stub.LookupBroadcast(
            broadcasts_v1_broadcast_query_service_pb2.LookupBroadcastRequest(
                broadcast_id=record.message,
            ),
            timeout=5,
        )


async def settle_pipeline_report_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineReportingService/FetchPipelineReport and hands what it keeps to the sink of
    its kind.
    """
    source = pipelines_v1_pipeline_reporting_service_pb2_grpc.PipelineReportingServiceStub(channel)
    found = await source.FetchPipelineReport(
        pipelines_v1_pipeline_reporting_service_pb2.FetchPipelineReportRequest(pipeline_id="default-settle-pipeline-report-message"),
        timeout=5,
    )
    entry = SettlePipelineReportMessageRecord(
        message=found.result.message,
        title=normalize(found.pipeline.title),
        correlation_id=found.result.correlation_id,
        pipeline_id=found.pipeline.pipeline_id,
    )
    sinks: list[SettlePipelineReportMessageTarget] = [
        SettlePipelineReportMessageImpactWorkflow(channel),
        SettlePipelineReportMessagePatientQuery(channel),
        SettlePipelineReportMessageBroadcastQuery(channel),
    ]
    await sinks[0].write(entry)
