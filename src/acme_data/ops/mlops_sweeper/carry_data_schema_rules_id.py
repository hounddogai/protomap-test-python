"""Carry data schema rules id: reads acme.datasets.v1.DataSchemaValidationService/GetDataSchemaRules and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import data_schema_validation_service_pb2 as datasets_v1_data_schema_validation_service_pb2
from acme.datasets.v1 import (
    data_schema_validation_service_pb2_grpc as datasets_v1_data_schema_validation_service_pb2_grpc,
)
from acme.notifications.v1 import notification_query_service_pb2 as notifications_v1_notification_query_service_pb2
from acme.notifications.v1 import (
    notification_query_service_pb2_grpc as notifications_v1_notification_query_service_pb2_grpc,
)
from acme.seating.v1 import seat_map_service_pb2 as seating_v1_seat_map_service_pb2
from acme.seating.v1 import seat_map_service_pb2_grpc as seating_v1_seat_map_service_pb2_grpc
from acme.seating.v1 import seating_pb2 as seating_v1_seating_pb2
from acme.yards.v1 import yard_query_service_pb2 as yards_v1_yard_query_service_pb2
from acme.yards.v1 import yard_query_service_pb2_grpc as yards_v1_yard_query_service_pb2_grpc


@dataclass(frozen=True)
class CarryDataSchemaRulesIdRecord:
    """What carry_data_schema_rules_id keeps of each GetDataSchemaRules response."""

    parent_id: str
    data_schema_id: str


class CarryDataSchemaRulesIdDestination(Protocol):
    """Where carry_data_schema_rules_id hands each record."""

    async def push(self, record: CarryDataSchemaRulesIdRecord) -> None: ...


class CarryDataSchemaRulesIdYardQuery:
    """Hands records to acme.yards.v1.YardQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_query_service_pb2_grpc.YardQueryServiceStub(channel)

    async def push(self, record: CarryDataSchemaRulesIdRecord) -> None:
        await self.stub.CountYards(
            yards_v1_yard_query_service_pb2.CountYardsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.data_schema_id),
                filter=yards_v1_yard_query_service_pb2.CountYardsRequest.Filter(region=record.parent_id),
            ),
            timeout=15,
        )


class CarryDataSchemaRulesIdNotificationQuery:
    """Hands records to acme.notifications.v1.NotificationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_query_service_pb2_grpc.NotificationQueryServiceStub(channel)

    async def push(self, record: CarryDataSchemaRulesIdRecord) -> None:
        await self.stub.LookupNotification(
            notifications_v1_notification_query_service_pb2.LookupNotificationRequest(
                notification_id=record.parent_id,
            ),
            timeout=15,
        )


class CarryDataSchemaRulesIdSeatMap:
    """Sends records to acme.seating.v1.SeatMapService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = seating_v1_seat_map_service_pb2_grpc.SeatMapServiceStub(channel)

    async def push(self, record: CarryDataSchemaRulesIdRecord) -> None:
        await self.stub.CloneSeatMap(
            seating_v1_seat_map_service_pb2.CloneSeatMapRequest(
                seat_map=seating_v1_seating_pb2.SeatMap(name=record.parent_id),
            ),
            timeout=15,
        )


async def carry_data_schema_rules_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DataSchemaValidationService/GetDataSchemaRules and hands what it keeps to the sink of
    its kind.
    """
    origin = datasets_v1_data_schema_validation_service_pb2_grpc.DataSchemaValidationServiceStub(channel)
    got = await origin.GetDataSchemaRules(
        datasets_v1_data_schema_validation_service_pb2.GetDataSchemaRulesRequest(data_schema_id="default-carry-data-schema-rules-id"),
        timeout=15,
    )
    record = CarryDataSchemaRulesIdRecord(
        parent_id=got.data_schema.parent_id,
        data_schema_id=got.data_schema.data_schema_id,
    )
    await act_on_carry_data_schema_rules_id(channel, "seat-map", record)


async def act_on_carry_data_schema_rules_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryDataSchemaRulesIdRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "yard-query": lambda: CarryDataSchemaRulesIdYardQuery(channel).push(record),
        "notification-query": lambda: CarryDataSchemaRulesIdNotificationQuery(channel).push(record),
        "seat-map": lambda: CarryDataSchemaRulesIdSeatMap(channel).push(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
