"""Copy pipeline step options id: reads acme.pipelines.v1.PipelineStepCalculationService/ComparePipelineStepOptions
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2 as analytics_v1_cohort_workflow_service_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2_grpc as analytics_v1_cohort_workflow_service_pb2_grpc
from acme.modelregistry.v1 import deployment_reporting_service_pb2 as modelregistry_v1_deployment_reporting_service_pb2
from acme.modelregistry.v1 import (
    deployment_reporting_service_pb2_grpc as modelregistry_v1_deployment_reporting_service_pb2_grpc,
)
from acme.pipelines.v1 import (
    pipeline_step_calculation_service_pb2 as pipelines_v1_pipeline_step_calculation_service_pb2,
)
from acme.pipelines.v1 import (
    pipeline_step_calculation_service_pb2_grpc as pipelines_v1_pipeline_step_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CopyPipelineStepOptionsIdRecord:
    """What copy_pipeline_step_options_id keeps of each ComparePipelineStepOptions response."""

    pipeline_step_id: str
    status: str


class CopyPipelineStepOptionsIdSink(Protocol):
    """Where copy_pipeline_step_options_id hands each record."""

    async def forward(self, record: CopyPipelineStepOptionsIdRecord) -> None: ...


class CopyPipelineStepOptionsIdCohortWorkflow:
    """Writes records to acme.analytics.v1.CohortWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_workflow_service_pb2_grpc.CohortWorkflowServiceStub(channel)

    async def forward(self, record: CopyPipelineStepOptionsIdRecord) -> None:
        await self.stub.StartCohortWorkflow(
            analytics_v1_cohort_workflow_service_pb2.StartCohortWorkflowRequest(
                cohort=analytics_v1_analytics_pb2.Cohort(cohort_id=record.pipeline_step_id),
            ),
            timeout=15,
        )


class CopyPipelineStepOptionsIdDeploymentReporting:
    """Sends records to acme.modelregistry.v1.DeploymentReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_reporting_service_pb2_grpc.DeploymentReportingServiceStub(channel)

    async def forward(self, record: CopyPipelineStepOptionsIdRecord) -> None:
        await self.stub.ListDeploymentReports(
            modelregistry_v1_deployment_reporting_service_pb2.ListDeploymentReportsRequest(
                filter=modelregistry_v1_deployment_reporting_service_pb2.ListDeploymentReportsRequest.Filter(
                    query=record.status,
                ),
                order_by=record.pipeline_step_id,
            ),
            timeout=15,
        )


async def copy_pipeline_step_options_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineStepCalculationService/ComparePipelineStepOptions and hands what it keeps to
    the sink of its kind.
    """
    upstream = pipelines_v1_pipeline_step_calculation_service_pb2_grpc.PipelineStepCalculationServiceStub(channel)
    response = await upstream.ComparePipelineStepOptions(
        pipelines_v1_pipeline_step_calculation_service_pb2.ComparePipelineStepOptionsRequest(reason="current-copy-pipeline-step-options-id"),
        timeout=15,
    )
    item = CopyPipelineStepOptionsIdRecord(
        pipeline_step_id=response.pipeline_step.pipeline_step_id,
        status=normalize(response.result.status),
    )
    sinks: dict[str, CopyPipelineStepOptionsIdSink] = {
        "cohort-workflow": CopyPipelineStepOptionsIdCohortWorkflow(channel),
        "deployment-reporting": CopyPipelineStepOptionsIdDeploymentReporting(channel),
    }
    sink = sinks.get(os.environ.get("COPY_PIPELINE_STEP_OPTIONS_ID_TARGET", ""))
    if sink is None:
        return
    await sink.forward(item)
