"""Propagate fuel cards id: reads acme.fuel.v1.FuelCardQueryService/SummarizeFuelCards and hands what it keeps to
acme.fulfillment.v1.FulfillmentQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.fuel.v1 import fuel_card_query_service_pb2 as fuel_v1_fuel_card_query_service_pb2
from acme.fuel.v1 import fuel_card_query_service_pb2_grpc as fuel_v1_fuel_card_query_service_pb2_grpc
from acme.fulfillment.v1 import fulfillment_query_service_pb2 as fulfillment_v1_fulfillment_query_service_pb2
from acme.fulfillment.v1 import fulfillment_query_service_pb2_grpc as fulfillment_v1_fulfillment_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PropagateFuelCardsIdRecord:
    """What propagate_fuel_cards_id keeps of each SummarizeFuelCards response."""

    report_id: str
    timezone: str
    correlation_id: str
    download_uri: str


class PropagateFuelCardsIdFulfillmentQuery:
    """Sends records to acme.fulfillment.v1.FulfillmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fulfillment_v1_fulfillment_query_service_pb2_grpc.FulfillmentQueryServiceStub(channel)

    async def send(self, record: PropagateFuelCardsIdRecord) -> None:
        await self.stub.BrowseFulfillments(
            fulfillment_v1_fulfillment_query_service_pb2.BrowseFulfillmentsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.download_uri),
                filter=fulfillment_v1_fulfillment_query_service_pb2.BrowseFulfillmentsRequest.Filter(
                    query=record.timezone,
                ),
            ),
            timeout=15,
        )


async def propagate_fuel_cards_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.fuel.v1.FuelCardQueryService/SummarizeFuelCards and hands what it keeps to
    acme.fulfillment.v1.FulfillmentQueryService.
    """
    reader = fuel_v1_fuel_card_query_service_pb2_grpc.FuelCardQueryServiceStub(channel)
    got = await reader.SummarizeFuelCards(
        fuel_v1_fuel_card_query_service_pb2.SummarizeFuelCardsRequest(reason="live-propagate-fuel-cards-id"),
        timeout=15,
    )
    item = PropagateFuelCardsIdRecord(
        report_id=got.report_id,
        timezone=normalize(got.period.timezone),
        correlation_id=got.result.correlation_id,
        download_uri=got.download_uri,
    )
    await PropagateFuelCardsIdFulfillmentQuery(channel).send(item)
