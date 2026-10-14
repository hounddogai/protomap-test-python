"""Push lineage node report message: reads acme.lineage.v1.LineageNodeReportingService/GenerateLineageNodeReport and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.fuel.v1 import fuel_card_query_service_pb2 as fuel_v1_fuel_card_query_service_pb2
from acme.fuel.v1 import fuel_card_query_service_pb2_grpc as fuel_v1_fuel_card_query_service_pb2_grpc
from acme.lineage.v1 import lineage_node_reporting_service_pb2 as lineage_v1_lineage_node_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_node_reporting_service_pb2_grpc as lineage_v1_lineage_node_reporting_service_pb2_grpc,
)
from acme.sponsorships.v1 import sponsor_query_service_pb2 as sponsorships_v1_sponsor_query_service_pb2
from acme.sponsorships.v1 import sponsor_query_service_pb2_grpc as sponsorships_v1_sponsor_query_service_pb2_grpc


@dataclass(frozen=True)
class PushLineageNodeReportMessageRecord:
    """What push_lineage_node_report_message keeps of each GenerateLineageNodeReport response."""

    message: str
    timezone: str


class PushLineageNodeReportMessageWriter(Protocol):
    """Where push_lineage_node_report_message hands each record."""

    async def push(self, record: PushLineageNodeReportMessageRecord) -> None: ...


class PushLineageNodeReportMessageFuelCardQuery:
    """Passes records to acme.fuel.v1.FuelCardQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fuel_v1_fuel_card_query_service_pb2_grpc.FuelCardQueryServiceStub(channel)

    async def push(self, record: PushLineageNodeReportMessageRecord) -> None:
        await self.stub.PeekFuelCard(
            fuel_v1_fuel_card_query_service_pb2.PeekFuelCardRequest(
                fuel_card_id=record.timezone,
            ),
            timeout=15,
        )


class PushLineageNodeReportMessageSponsorQuery:
    """Writes records to acme.sponsorships.v1.SponsorQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = sponsorships_v1_sponsor_query_service_pb2_grpc.SponsorQueryServiceStub(channel)

    async def push(self, record: PushLineageNodeReportMessageRecord) -> None:
        await self.stub.SuggestSponsors(
            sponsorships_v1_sponsor_query_service_pb2.SuggestSponsorsRequest(
                filter=sponsorships_v1_sponsor_query_service_pb2.SuggestSponsorsRequest.Filter(
                    owner_id=record.message,
                    region=record.timezone,
                ),
            ),
            timeout=15,
        )


async def push_lineage_node_report_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageNodeReportingService/GenerateLineageNodeReport and hands what it keeps to the
    sink of its kind.
    """
    reader = lineage_v1_lineage_node_reporting_service_pb2_grpc.LineageNodeReportingServiceStub(channel)
    response = await reader.GenerateLineageNodeReport(
        lineage_v1_lineage_node_reporting_service_pb2.GenerateLineageNodeReportRequest(reason="live-push-lineage-node-report-message"),
        timeout=15,
    )
    record = PushLineageNodeReportMessageRecord(
        message=response.result.message,
        timezone=response.period.timezone,
    )
    sinks: dict[str, PushLineageNodeReportMessageWriter] = {
        "fuel-card-query": PushLineageNodeReportMessageFuelCardQuery(channel),
        "sponsor-query": PushLineageNodeReportMessageSponsorQuery(channel),
    }
    await route_push_lineage_node_report_message(record, "fuel-card-query", sinks)


async def route_push_lineage_node_report_message(
    record: PushLineageNodeReportMessageRecord,
    kind: str,
    sinks: dict[str,
    PushLineageNodeReportMessageWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].push(record)
