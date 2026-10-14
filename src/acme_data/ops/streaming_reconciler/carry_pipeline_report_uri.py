"""Carry pipeline report uri: reads acme.pipelines.v1.PipelineReportingService/GeneratePipelineReport and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_version_query_service_pb2 as datasets_v1_dataset_version_query_service_pb2
from acme.datasets.v1 import (
    dataset_version_query_service_pb2_grpc as datasets_v1_dataset_version_query_service_pb2_grpc,
)
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2 as featureflags_v1_feature_flag_validation_service_pb2,
)
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2_grpc as featureflags_v1_feature_flag_validation_service_pb2_grpc,
)
from acme.lineage.v1 import impact_workflow_service_pb2 as lineage_v1_impact_workflow_service_pb2
from acme.lineage.v1 import impact_workflow_service_pb2_grpc as lineage_v1_impact_workflow_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.pipelines.v1 import pipeline_calculation_service_pb2 as pipelines_v1_pipeline_calculation_service_pb2
from acme.pipelines.v1 import (
    pipeline_calculation_service_pb2_grpc as pipelines_v1_pipeline_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_reporting_service_pb2 as pipelines_v1_pipeline_reporting_service_pb2
from acme.pipelines.v1 import pipeline_reporting_service_pb2_grpc as pipelines_v1_pipeline_reporting_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryPipelineReportUriRecord:
    """What carry_pipeline_report_uri keeps of each GeneratePipelineReport response."""

    download_uri: str
    status: str
    report_id: str


class CarryPipelineReportUriDestination(Protocol):
    """Where carry_pipeline_report_uri hands each record."""

    async def deliver(self, record: CarryPipelineReportUriRecord) -> None: ...


class CarryPipelineReportUriDatasetVersionQuery:
    """Hands records to acme.datasets.v1.DatasetVersionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_query_service_pb2_grpc.DatasetVersionQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryPipelineReportUriRecord) -> None:
        await self.stub.PeekDatasetVersion(
            datasets_v1_dataset_version_query_service_pb2.PeekDatasetVersionRequest(
                dataset_version_id=record.status,
            ),
            timeout=15,
        )


class CarryPipelineReportUriFeatureFlagValidation:
    """Sends records to acme.featureflags.v1.FeatureFlagValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_validation_service_pb2_grpc.FeatureFlagValidationServiceStub(channel)

    async def deliver(self, record: CarryPipelineReportUriRecord) -> None:
        await self.stub.GetFeatureFlagRules(
            featureflags_v1_feature_flag_validation_service_pb2.GetFeatureFlagRulesRequest(
                feature_flag_id=record.report_id,
            ),
            timeout=15,
        )


class CarryPipelineReportUriPipelineCalculation:
    """Writes records to acme.pipelines.v1.PipelineCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_calculation_service_pb2_grpc.PipelineCalculationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryPipelineReportUriRecord) -> None:
        await self.stub.ExplainPipelineCalculation(
            pipelines_v1_pipeline_calculation_service_pb2.ExplainPipelineCalculationRequest(
                pipeline_id=record.report_id,
            ),
            timeout=15,
        )


class CarryPipelineReportUriImpactWorkflow:
    """Writes records to acme.lineage.v1.ImpactWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_workflow_service_pb2_grpc.ImpactWorkflowServiceStub(channel)

    async def deliver(self, record: CarryPipelineReportUriRecord) -> None:
        await self.stub.AdvanceImpactWorkflow(
            lineage_v1_impact_workflow_service_pb2.AdvanceImpactWorkflowRequest(
                impact=lineage_v1_lineage_pb2.Impact(subject=record.status),
                details=lineage_v1_impact_workflow_service_pb2.AdvanceImpactWorkflowRequest.Details(
                    initiated_by=record.download_uri,
                ),
            ),
            timeout=15,
        )


async def carry_pipeline_report_uri(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineReportingService/GeneratePipelineReport and hands what it keeps to the sink
    of its kind.
    """
    upstream = pipelines_v1_pipeline_reporting_service_pb2_grpc.PipelineReportingServiceStub(channel)
    got = await upstream.GeneratePipelineReport(
        pipelines_v1_pipeline_reporting_service_pb2.GeneratePipelineReportRequest(pipeline_id="nightly-carry-pipeline-report-uri"),
        timeout=15,
    )
    row = CarryPipelineReportUriRecord(
        download_uri=normalize(got.download_uri),
        status=got.result.status,
        report_id=normalize(got.report_id),
    )
    await act_on_carry_pipeline_report_uri(channel, "pipeline-calculation", row)


async def act_on_carry_pipeline_report_uri(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryPipelineReportUriRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "dataset-version-query": lambda: CarryPipelineReportUriDatasetVersionQuery(channel).deliver(record),
        "feature-flag-validation": lambda: CarryPipelineReportUriFeatureFlagValidation(channel).deliver(record),
        "pipeline-calculation": lambda: CarryPipelineReportUriPipelineCalculation(channel).deliver(record),
        "impact-workflow": lambda: CarryPipelineReportUriImpactWorkflow(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
