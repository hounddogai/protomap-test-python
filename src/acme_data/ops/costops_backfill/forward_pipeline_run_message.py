"""Forward pipeline run message: reads acme.pipelines.v1.PipelineRunLifecycleService/ReinstatePipelineRun and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_query_service_pb2 as datasets_v1_dataset_query_service_pb2
from acme.datasets.v1 import dataset_query_service_pb2_grpc as datasets_v1_dataset_query_service_pb2_grpc
from acme.driverapp.v1 import driver_home_service_pb2 as driverapp_v1_driver_home_service_pb2
from acme.driverapp.v1 import driver_home_service_pb2_grpc as driverapp_v1_driver_home_service_pb2_grpc
from acme.driverapp.v1 import driverapp_pb2 as driverapp_v1_driverapp_pb2
from acme.featureflags.v1 import feature_flag_query_service_pb2 as featureflags_v1_feature_flag_query_service_pb2
from acme.featureflags.v1 import (
    feature_flag_query_service_pb2_grpc as featureflags_v1_feature_flag_query_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_lifecycle_service_pb2 as pipelines_v1_pipeline_run_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc,
)


@dataclass(frozen=True)
class ForwardPipelineRunMessageRecord:
    """What forward_pipeline_run_message keeps of each ReinstatePipelineRun response."""

    message: str
    correlation_id: str
    subject: str
    reference_id: str


class ForwardPipelineRunMessageWriter(Protocol):
    """Where forward_pipeline_run_message hands each record."""

    async def apply(self, record: ForwardPipelineRunMessageRecord) -> None: ...


class ForwardPipelineRunMessageDatasetQuery:
    """Hands records to acme.datasets.v1.DatasetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_query_service_pb2_grpc.DatasetQueryServiceStub(channel)

    async def apply(self, record: ForwardPipelineRunMessageRecord) -> None:
        await self.stub.LookupDataset(
            datasets_v1_dataset_query_service_pb2.LookupDatasetRequest(
                dataset_id=record.subject,
            ),
            timeout=10,
        )


class ForwardPipelineRunMessageDriverHome:
    """Writes records to acme.driverapp.v1.DriverHomeService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = driverapp_v1_driver_home_service_pb2_grpc.DriverHomeServiceStub(channel)

    async def apply(self, record: ForwardPipelineRunMessageRecord) -> None:
        await self.stub.CloneDriverHome(
            driverapp_v1_driver_home_service_pb2.CloneDriverHomeRequest(
                driver_home=driverapp_v1_driverapp_pb2.DriverHome(driver_home_id=record.correlation_id),
            ),
            timeout=10,
        )


class ForwardPipelineRunMessageFeatureFlagQuery:
    """Passes records to acme.featureflags.v1.FeatureFlagQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_query_service_pb2_grpc.FeatureFlagQueryServiceStub(channel)

    async def apply(self, record: ForwardPipelineRunMessageRecord) -> None:
        await self.stub.PeekFeatureFlag(
            featureflags_v1_feature_flag_query_service_pb2.PeekFeatureFlagRequest(
                feature_flag_id=record.reference_id,
            ),
            timeout=10,
        )


async def forward_pipeline_run_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineRunLifecycleService/ReinstatePipelineRun and hands what it keeps to the sink
    of its kind.
    """
    reader = pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc.PipelineRunLifecycleServiceStub(channel)
    reply = await reader.ReinstatePipelineRun(
        pipelines_v1_pipeline_run_lifecycle_service_pb2.ReinstatePipelineRunRequest(reason="nightly-forward-pipeline-run-message"),
        timeout=10,
    )
    item = ForwardPipelineRunMessageRecord(
        message=reply.result.message,
        correlation_id=reply.result.correlation_id,
        subject=reply.pipeline_run.subject,
        reference_id=reply.outcome.reference_id,
    )
    await act_on_forward_pipeline_run_message(channel, "feature-flag-query", item)


async def act_on_forward_pipeline_run_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: ForwardPipelineRunMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "dataset-query": lambda: ForwardPipelineRunMessageDatasetQuery(channel).apply(record),
        "driver-home": lambda: ForwardPipelineRunMessageDriverHome(channel).apply(record),
        "feature-flag-query": lambda: ForwardPipelineRunMessageFeatureFlagQuery(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
