"""Relay pipeline workflows token: reads acme.pipelines.v1.PipelineWorkflowService/ListPipelineWorkflows and hands
what it keeps to acme.admissions.v1.AdmissionQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_workflow_service_pb2 as pipelines_v1_pipeline_workflow_service_pb2
from acme.pipelines.v1 import pipeline_workflow_service_pb2_grpc as pipelines_v1_pipeline_workflow_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayPipelineWorkflowsTokenRecord:
    """What relay_pipeline_workflows_token keeps of each ListPipelineWorkflows response."""

    next_page_token: str
    correlation_id: str
    message: str


class RelayPipelineWorkflowsTokenAdmissionQuery:
    """Hands records to acme.admissions.v1.AdmissionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)

    async def write(self, record: RelayPipelineWorkflowsTokenRecord) -> None:
        await self.stub.PeekAdmission(
            admissions_v1_admission_query_service_pb2.PeekAdmissionRequest(
                admission_id=record.correlation_id,
            ),
            timeout=15,
        )


async def relay_pipeline_workflows_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineWorkflowService/ListPipelineWorkflows and hands what it keeps to
    acme.admissions.v1.AdmissionQueryService.
    """
    origin = pipelines_v1_pipeline_workflow_service_pb2_grpc.PipelineWorkflowServiceStub(channel)
    response = await origin.ListPipelineWorkflows(
        pipelines_v1_pipeline_workflow_service_pb2.ListPipelineWorkflowsRequest(order_by="default-relay-pipeline-workflows-token"),
        timeout=15,
    )
    record = RelayPipelineWorkflowsTokenRecord(
        next_page_token=normalize(response.page_info.next_page_token),
        correlation_id=response.result.correlation_id,
        message=response.result.message,
    )
    await RelayPipelineWorkflowsTokenAdmissionQuery(channel).write(record)
