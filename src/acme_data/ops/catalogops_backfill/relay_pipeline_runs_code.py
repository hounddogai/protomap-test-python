"""Relay pipeline runs code: reads acme.pipelines.v1.PipelineRunCalculationService/RecalculatePipelineRuns and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2 as datahub_v1_data_share_reporting_service_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2_grpc as datahub_v1_data_share_reporting_service_pb2_grpc
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2 as modelregistry_v1_model_version_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2_grpc as modelregistry_v1_model_version_lifecycle_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_calculation_service_pb2 as pipelines_v1_pipeline_run_calculation_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_calculation_service_pb2_grpc as pipelines_v1_pipeline_run_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayPipelineRunsCodeRecord:
    """What relay_pipeline_runs_code keeps of each RecalculatePipelineRuns response."""

    currency_code: str
    pipeline_run_id: str


class RelayPipelineRunsCodeSink(Protocol):
    """Where relay_pipeline_runs_code hands each record."""

    async def deliver(self, record: RelayPipelineRunsCodeRecord) -> None: ...


class RelayPipelineRunsCodeModelVersionLifecycle:
    """Sends records to acme.modelregistry.v1.ModelVersionLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_lifecycle_service_pb2_grpc.ModelVersionLifecycleServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RelayPipelineRunsCodeRecord) -> None:
        await self.stub.SuspendModelVersion(
            modelregistry_v1_model_version_lifecycle_service_pb2.SuspendModelVersionRequest(
                model_version_id=record.pipeline_run_id,
            ),
            timeout=5,
        )


class RelayPipelineRunsCodeDataShareReporting:
    """Sends records to acme.datahub.v1.DataShareReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_reporting_service_pb2_grpc.DataShareReportingServiceStub(channel)

    async def deliver(self, record: RelayPipelineRunsCodeRecord) -> None:
        await self.stub.CountDataShareTotals(
            datahub_v1_data_share_reporting_service_pb2.CountDataShareTotalsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.pipeline_run_id),
                order_by=record.currency_code,
            ),
            timeout=5,
        )


async def relay_pipeline_runs_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunCalculationService/RecalculatePipelineRuns and hands what it keeps to the
    sink of its kind.
    """
    upstream = pipelines_v1_pipeline_run_calculation_service_pb2_grpc.PipelineRunCalculationServiceStub(channel)
    reply = await upstream.RecalculatePipelineRuns(
        pipelines_v1_pipeline_run_calculation_service_pb2.RecalculatePipelineRunsRequest(pipeline_run_id="nightly-relay-pipeline-runs-code"),
        timeout=5,
    )
    row = RelayPipelineRunsCodeRecord(
        currency_code=reply.breakdown.currency_code,
        pipeline_run_id=reply.pipeline_run.pipeline_run_id,
    )
    sinks: list[RelayPipelineRunsCodeSink] = [
        RelayPipelineRunsCodeModelVersionLifecycle(channel),
        RelayPipelineRunsCodeDataShareReporting(channel),
    ]
    await sinks[0].deliver(row)
