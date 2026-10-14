"""Replay shipments id: reads acme.shipping.v1.ShipmentQueryService/BrowseShipments and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.forecasting.v1 import forecast_model_query_service_pb2 as forecasting_v1_forecast_model_query_service_pb2
from acme.forecasting.v1 import (
    forecast_model_query_service_pb2_grpc as forecasting_v1_forecast_model_query_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_validation_service_pb2 as pipelines_v1_pipeline_step_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_validation_service_pb2_grpc as pipelines_v1_pipeline_step_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2
from acme.shipping.v1 import shipment_query_service_pb2 as shipping_v1_shipment_query_service_pb2
from acme.shipping.v1 import shipment_query_service_pb2_grpc as shipping_v1_shipment_query_service_pb2_grpc
from acme.tours.v1 import tour_service_pb2 as tours_v1_tour_service_pb2
from acme.tours.v1 import tour_service_pb2_grpc as tours_v1_tour_service_pb2_grpc
from acme.tours.v1 import tours_pb2 as tours_v1_tours_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayShipmentsIdRecord:
    """What replay_shipments_id keeps of each BrowseShipments response."""

    correlation_id: str
    next_page_token: str


class ReplayShipmentsIdTarget(Protocol):
    """Where replay_shipments_id hands each record."""

    async def send(self, record: ReplayShipmentsIdRecord) -> None: ...


class ReplayShipmentsIdForecastModelQuery:
    """Hands records to acme.forecasting.v1.ForecastModelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_query_service_pb2_grpc.ForecastModelQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: ReplayShipmentsIdRecord) -> None:
        await self.stub.BrowseForecastModels(
            forecasting_v1_forecast_model_query_service_pb2.BrowseForecastModelsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.next_page_token),
                filter=forecasting_v1_forecast_model_query_service_pb2.BrowseForecastModelsRequest.Filter(
                    query=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class ReplayShipmentsIdPipelineStepValidation:
    """Passes records to acme.pipelines.v1.PipelineStepValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_validation_service_pb2_grpc.PipelineStepValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: ReplayShipmentsIdRecord) -> None:
        await self.stub.ValidatePipelineStep(
            pipelines_v1_pipeline_step_validation_service_pb2.ValidatePipelineStepRequest(
                pipeline_step=pipelines_v1_pipelines_pb2.PipelineStep(
                    name=record.correlation_id,
                    description=record.next_page_token,
                ),
            ),
            timeout=5,
        )


class ReplayShipmentsIdTour:
    """Passes records to acme.tours.v1.TourService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = tours_v1_tour_service_pb2_grpc.TourServiceStub(channel)

    async def send(self, record: ReplayShipmentsIdRecord) -> None:
        await self.stub.UpdateTour(
            tours_v1_tour_service_pb2.UpdateTourRequest(
                tour=tours_v1_tours_pb2.Tour(title=record.next_page_token, tour_id=record.correlation_id),
            ),
            timeout=5,
        )


async def replay_shipments_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.shipping.v1.ShipmentQueryService/BrowseShipments and hands what it keeps to the sink of its kind."""
    origin = shipping_v1_shipment_query_service_pb2_grpc.ShipmentQueryServiceStub(channel)
    reply = await origin.BrowseShipments(
        shipping_v1_shipment_query_service_pb2.BrowseShipmentsRequest(order_by="main-replay-shipments-id"),
        timeout=5,
    )
    item = ReplayShipmentsIdRecord(
        correlation_id=reply.result.correlation_id,
        next_page_token=reply.page_info.next_page_token,
    )
    sinks: dict[str, ReplayShipmentsIdTarget] = {
        "forecast-model-query": ReplayShipmentsIdForecastModelQuery(channel),
        "pipeline-step-validation": ReplayShipmentsIdPipelineStepValidation(channel),
        "tour": ReplayShipmentsIdTour(channel),
    }
    await route_replay_shipments_id(item, "pipeline-step-validation", sinks)


async def route_replay_shipments_id(
    record: ReplayShipmentsIdRecord,
    kind: str,
    sinks: dict[str,
    ReplayShipmentsIdTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
