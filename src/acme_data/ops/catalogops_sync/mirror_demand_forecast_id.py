"""Mirror demand forecast id: reads acme.forecasting.v1.DemandForecastService/UpdateDemandForecast and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2 as featurestore_v1_feature_view_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2_grpc as featurestore_v1_feature_view_lifecycle_service_pb2_grpc,
)
from acme.forecasting.v1 import demand_forecast_service_pb2 as forecasting_v1_demand_forecast_service_pb2
from acme.forecasting.v1 import demand_forecast_service_pb2_grpc as forecasting_v1_demand_forecast_service_pb2_grpc
from acme.identity.v1 import identity_pb2 as identity_v1_identity_pb2
from acme.identity.v1 import user_service_pb2 as identity_v1_user_service_pb2
from acme.identity.v1 import user_service_pb2_grpc as identity_v1_user_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorDemandForecastIdRecord:
    """What mirror_demand_forecast_id keeps of each UpdateDemandForecast response."""

    demand_forecast_id: str
    message: str


class MirrorDemandForecastIdWriter(Protocol):
    """Where mirror_demand_forecast_id hands each record."""

    async def push(self, record: MirrorDemandForecastIdRecord) -> None: ...


class MirrorDemandForecastIdUser:
    """Writes records to acme.identity.v1.UserService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = identity_v1_user_service_pb2_grpc.UserServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorDemandForecastIdRecord) -> None:
        await self.stub.UpdateUser(
            identity_v1_user_service_pb2.UpdateUserRequest(
                user=identity_v1_identity_pb2.User(user_id=record.demand_forecast_id),
            ),
            timeout=30,
        )


class MirrorDemandForecastIdPipelineRunApproval:
    """Sends records to acme.pipelines.v1.PipelineRunApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)

    async def push(self, record: MirrorDemandForecastIdRecord) -> None:
        await self.stub.ApprovePipelineRun(
            pipelines_v1_pipeline_run_approval_service_pb2.ApprovePipelineRunRequest(
                reason=record.message,
                pipeline_run_id=record.demand_forecast_id,
            ),
            timeout=30,
        )


class MirrorDemandForecastIdFeatureViewLifecycle:
    """Passes records to acme.featurestore.v1.FeatureViewLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_lifecycle_service_pb2_grpc.FeatureViewLifecycleServiceStub(channel)

    async def push(self, record: MirrorDemandForecastIdRecord) -> None:
        await self.stub.SuspendFeatureView(
            featurestore_v1_feature_view_lifecycle_service_pb2.SuspendFeatureViewRequest(
                reason=record.message,
                feature_view_id=record.demand_forecast_id,
            ),
            timeout=30,
        )


async def mirror_demand_forecast_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.DemandForecastService/UpdateDemandForecast and hands what it keeps to the sink of
    its kind.
    """
    upstream = forecasting_v1_demand_forecast_service_pb2_grpc.DemandForecastServiceStub(channel)
    found = await upstream.UpdateDemandForecast(
        forecasting_v1_demand_forecast_service_pb2.UpdateDemandForecastRequest(),
        timeout=30,
    )
    record = MirrorDemandForecastIdRecord(
        demand_forecast_id=normalize(found.demand_forecast.demand_forecast_id),
        message=normalize(found.result.message),
    )
    sinks: dict[str, MirrorDemandForecastIdWriter] = {
        "user": MirrorDemandForecastIdUser(channel),
        "pipeline-run-approval": MirrorDemandForecastIdPipelineRunApproval(channel),
        "feature-view-lifecycle": MirrorDemandForecastIdFeatureViewLifecycle(channel),
    }
    for kind, sink in sinks.items():
        if kind != "user":
            continue
        await sink.push(record)
