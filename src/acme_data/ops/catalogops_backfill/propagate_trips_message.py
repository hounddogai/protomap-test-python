"""Propagate trips message: reads acme.travel.v1.TripQueryService/SuggestTrips and hands what it keeps to
acme.modelregistry.v1.RegisteredModelQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.modelregistry.v1 import (
    registered_model_query_service_pb2 as modelregistry_v1_registered_model_query_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_query_service_pb2_grpc as modelregistry_v1_registered_model_query_service_pb2_grpc,
)
from acme.travel.v1 import trip_query_service_pb2 as travel_v1_trip_query_service_pb2
from acme.travel.v1 import trip_query_service_pb2_grpc as travel_v1_trip_query_service_pb2_grpc


@dataclass(frozen=True)
class PropagateTripsMessageRecord:
    """What propagate_trips_message keeps of each SuggestTrips response."""

    message: str
    next_page_token: str
    correlation_id: str


class PropagateTripsMessageRegisteredModelQuery:
    """Writes records to acme.modelregistry.v1.RegisteredModelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_query_service_pb2_grpc.RegisteredModelQueryServiceStub(channel)

    async def push(self, record: PropagateTripsMessageRecord) -> None:
        await self.stub.LookupRegisteredModel(
            modelregistry_v1_registered_model_query_service_pb2.LookupRegisteredModelRequest(
                registered_model_id=record.next_page_token,
            ),
            timeout=15,
        )


async def propagate_trips_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.travel.v1.TripQueryService/SuggestTrips and hands what it keeps to
    acme.modelregistry.v1.RegisteredModelQueryService.
    """
    upstream = travel_v1_trip_query_service_pb2_grpc.TripQueryServiceStub(channel)
    reply = await upstream.SuggestTrips(
        travel_v1_trip_query_service_pb2.SuggestTripsRequest(order_by="primary-propagate-trips-message"),
        timeout=15,
    )
    row = PropagateTripsMessageRecord(
        message=reply.result.message,
        next_page_token=reply.page_info.next_page_token,
        correlation_id=reply.result.correlation_id,
    )
    await PropagateTripsMessageRegisteredModelQuery(channel).push(row)
