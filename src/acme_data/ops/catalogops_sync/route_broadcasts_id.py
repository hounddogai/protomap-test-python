"""Route broadcasts id: reads acme.broadcasts.v1.BroadcastQueryService/ResolveBroadcasts and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2 as anomalies_v1_anomaly_feedback_workflow_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2_grpc as anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc,
)
from acme.broadcasts.v1 import broadcast_query_service_pb2 as broadcasts_v1_broadcast_query_service_pb2
from acme.broadcasts.v1 import broadcast_query_service_pb2_grpc as broadcasts_v1_broadcast_query_service_pb2_grpc
from acme.driverapp.v1 import driver_home_query_service_pb2 as driverapp_v1_driver_home_query_service_pb2
from acme.driverapp.v1 import driver_home_query_service_pb2_grpc as driverapp_v1_driver_home_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_sync_service_pb2 as pipelines_v1_pipeline_sync_service_pb2
from acme.pipelines.v1 import pipeline_sync_service_pb2_grpc as pipelines_v1_pipeline_sync_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteBroadcastsIdRecord:
    """What route_broadcasts_id keeps of each ResolveBroadcasts response."""

    correlation_id: str
    next_page_token: str


class RouteBroadcastsIdDestination(Protocol):
    """Where route_broadcasts_id hands each record."""

    async def write(self, record: RouteBroadcastsIdRecord) -> None: ...


class RouteBroadcastsIdAnomalyFeedbackWorkflow:
    """Writes records to acme.anomalies.v1.AnomalyFeedbackWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc.AnomalyFeedbackWorkflowServiceStub(channel)

    async def write(self, record: RouteBroadcastsIdRecord) -> None:
        await self.stub.RetryAnomalyFeedbackWorkflow(
            anomalies_v1_anomaly_feedback_workflow_service_pb2.RetryAnomalyFeedbackWorkflowRequest(
                anomaly_feedback_id=record.next_page_token,
                details=anomalies_v1_anomaly_feedback_workflow_service_pb2.RetryAnomalyFeedbackWorkflowRequest.Details(
                    step=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class RouteBroadcastsIdDriverHomeQuery:
    """Sends records to acme.driverapp.v1.DriverHomeQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = driverapp_v1_driver_home_query_service_pb2_grpc.DriverHomeQueryServiceStub(channel)

    async def write(self, record: RouteBroadcastsIdRecord) -> None:
        await self.stub.CountDriverHomes(
            driverapp_v1_driver_home_query_service_pb2.CountDriverHomesRequest(
                order_by=record.correlation_id,
            ),
            timeout=15,
        )


class RouteBroadcastsIdPipelineSync:
    """Sends records to acme.pipelines.v1.PipelineSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_sync_service_pb2_grpc.PipelineSyncServiceStub(channel)

    async def write(self, record: RouteBroadcastsIdRecord) -> None:
        await self.stub.SyncPipelines(
            pipelines_v1_pipeline_sync_service_pb2.SyncPipelinesRequest(
                details=pipelines_v1_pipeline_sync_service_pb2.SyncPipelinesRequest.Details(
                    cursor=record.next_page_token,
                ),
                pipeline=pipelines_v1_pipelines_pb2.Pipeline(pipeline_id=record.correlation_id),
            ),
            timeout=15,
        )


class RouteBroadcastsIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: RouteBroadcastsIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def route_broadcasts_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.broadcasts.v1.BroadcastQueryService/ResolveBroadcasts and hands what it keeps to the sink of its
    kind.
    """
    origin = broadcasts_v1_broadcast_query_service_pb2_grpc.BroadcastQueryServiceStub(channel)
    got = await origin.ResolveBroadcasts(
        broadcasts_v1_broadcast_query_service_pb2.ResolveBroadcastsRequest(),
        timeout=15,
    )
    record = RouteBroadcastsIdRecord(
        correlation_id=got.result.correlation_id,
        next_page_token=got.page_info.next_page_token,
    )
    await deliver_route_broadcasts_id(channel, "driver-home-query", record)


async def deliver_route_broadcasts_id(channel: grpc.aio.Channel, kind: str, record: RouteBroadcastsIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: RouteBroadcastsIdDestination
    match kind:
        case "anomaly-feedback-workflow":
            sink = RouteBroadcastsIdAnomalyFeedbackWorkflow(channel)
        case "driver-home-query":
            sink = RouteBroadcastsIdDriverHomeQuery(channel)
        case "pipeline-sync":
            sink = RouteBroadcastsIdPipelineSync(channel)
        case _:
            sink = RouteBroadcastsIdLogOnly()
    await sink.write(record)
