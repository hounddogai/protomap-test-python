"""Settle seat map id: reads acme.seating.v1.SeatMapService/GetSeatMap and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_workflow_service_pb2 as analytics_v1_funnel_workflow_service_pb2
from acme.analytics.v1 import funnel_workflow_service_pb2_grpc as analytics_v1_funnel_workflow_service_pb2_grpc
from acme.anomalies.v1 import (
    anomaly_feedback_calculation_service_pb2 as anomalies_v1_anomaly_feedback_calculation_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_calculation_service_pb2_grpc as anomalies_v1_anomaly_feedback_calculation_service_pb2_grpc,
)
from acme.datasets.v1 import dataset_query_service_pb2 as datasets_v1_dataset_query_service_pb2
from acme.datasets.v1 import dataset_query_service_pb2_grpc as datasets_v1_dataset_query_service_pb2_grpc
from acme.seating.v1 import seat_map_service_pb2 as seating_v1_seat_map_service_pb2
from acme.seating.v1 import seat_map_service_pb2_grpc as seating_v1_seat_map_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettleSeatMapIdRecord:
    """What settle_seat_map_id keeps of each GetSeatMap response."""

    correlation_id: str
    seat_map_id: str
    name: str


class SettleSeatMapIdWriter(Protocol):
    """Where settle_seat_map_id hands each record."""

    async def push(self, record: SettleSeatMapIdRecord) -> None: ...


class SettleSeatMapIdFunnelWorkflow:
    """Sends records to acme.analytics.v1.FunnelWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_workflow_service_pb2_grpc.FunnelWorkflowServiceStub(channel)

    @retry_transient
    async def push(self, record: SettleSeatMapIdRecord) -> None:
        await self.stub.RetryFunnelWorkflow(
            analytics_v1_funnel_workflow_service_pb2.RetryFunnelWorkflowRequest(
                details=analytics_v1_funnel_workflow_service_pb2.RetryFunnelWorkflowRequest.Details(
                    initiated_by=record.name,
                ),
            ),
            timeout=15,
        )


class SettleSeatMapIdDatasetQuery:
    """Sends records to acme.datasets.v1.DatasetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_query_service_pb2_grpc.DatasetQueryServiceStub(channel)

    async def push(self, record: SettleSeatMapIdRecord) -> None:
        await self.stub.FindDatasets(
            datasets_v1_dataset_query_service_pb2.FindDatasetsRequest(
                filter=datasets_v1_dataset_query_service_pb2.FindDatasetsRequest.Filter(query=record.correlation_id),
            ),
            timeout=15,
        )


class SettleSeatMapIdAnomalyFeedbackCalculation:
    """Sends records to acme.anomalies.v1.AnomalyFeedbackCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_calculation_service_pb2_grpc.AnomalyFeedbackCalculationServiceStub(
            channel,
        )

    async def push(self, record: SettleSeatMapIdRecord) -> None:
        await self.stub.GetAnomalyFeedbackRates(
            anomalies_v1_anomaly_feedback_calculation_service_pb2.GetAnomalyFeedbackRatesRequest(
                anomaly_feedback_id=record.name,
            ),
            timeout=15,
        )


class SettleSeatMapIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: SettleSeatMapIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def settle_seat_map_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.seating.v1.SeatMapService/GetSeatMap and hands what it keeps to the sink of its kind."""
    origin = seating_v1_seat_map_service_pb2_grpc.SeatMapServiceStub(channel)
    reply = await origin.GetSeatMap(
        seating_v1_seat_map_service_pb2.GetSeatMapRequest(seat_map_id="main-settle-seat-map-id"),
        timeout=15,
    )
    entry = SettleSeatMapIdRecord(
        correlation_id=reply.result.correlation_id,
        seat_map_id=reply.seat_map.seat_map_id,
        name=reply.seat_map.name,
    )
    await dispatch_settle_seat_map_id(channel, "funnel-workflow", entry)


async def dispatch_settle_seat_map_id(channel: grpc.aio.Channel, kind: str, record: SettleSeatMapIdRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = SettleSeatMapIdLogOnly().push
    if kind == "funnel-workflow":
        write = SettleSeatMapIdFunnelWorkflow(channel).push
    elif kind == "dataset-query":
        write = SettleSeatMapIdDatasetQuery(channel).push
    elif kind == "anomaly-feedback-calculation":
        write = SettleSeatMapIdAnomalyFeedbackCalculation(channel).push
    await write(record)
