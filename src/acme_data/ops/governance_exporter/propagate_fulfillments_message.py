"""Propagate fulfillments message: reads acme.fulfillment.v1.FulfillmentQueryService/SummarizeFulfillments and hands
what it keeps to acme.recommendations.v1.RecommendationSetService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.fulfillment.v1 import fulfillment_query_service_pb2 as fulfillment_v1_fulfillment_query_service_pb2
from acme.fulfillment.v1 import fulfillment_query_service_pb2_grpc as fulfillment_v1_fulfillment_query_service_pb2_grpc
from acme.recommendations.v1 import recommendation_set_service_pb2 as recommendations_v1_recommendation_set_service_pb2
from acme.recommendations.v1 import (
    recommendation_set_service_pb2_grpc as recommendations_v1_recommendation_set_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PropagateFulfillmentsMessageRecord:
    """What propagate_fulfillments_message keeps of each SummarizeFulfillments response."""

    message: str
    correlation_id: str
    download_uri: str


class PropagateFulfillmentsMessageRecommendationSet:
    """Passes records to acme.recommendations.v1.RecommendationSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_service_pb2_grpc.RecommendationSetServiceStub(channel)

    async def write(self, record: PropagateFulfillmentsMessageRecord) -> None:
        await self.stub.CreateRecommendationSet(
            recommendations_v1_recommendation_set_service_pb2.CreateRecommendationSetRequest(
                request_id=record.message,
                recommendation_set=recommendations_v1_recommendations_pb2.RecommendationSet(number=record.download_uri),
            ),
            timeout=30,
        )


async def propagate_fulfillments_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.fulfillment.v1.FulfillmentQueryService/SummarizeFulfillments and hands what it keeps to
    acme.recommendations.v1.RecommendationSetService.
    """
    reader = fulfillment_v1_fulfillment_query_service_pb2_grpc.FulfillmentQueryServiceStub(channel)
    reply = await reader.SummarizeFulfillments(
        fulfillment_v1_fulfillment_query_service_pb2.SummarizeFulfillmentsRequest(reason="main-propagate-fulfillments-message"),
        timeout=30,
    )
    item = PropagateFulfillmentsMessageRecord(
        message=normalize(reply.result.message),
        correlation_id=reply.result.correlation_id,
        download_uri=reply.download_uri,
    )
    await PropagateFulfillmentsMessageRecommendationSet(channel).write(item)
