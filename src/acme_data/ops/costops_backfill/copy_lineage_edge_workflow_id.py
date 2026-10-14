"""Copy lineage edge workflow id: reads acme.lineage.v1.LineageEdgeWorkflowService/RetryLineageEdgeWorkflow and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.community.v1 import forum_query_service_pb2 as community_v1_forum_query_service_pb2
from acme.community.v1 import forum_query_service_pb2_grpc as community_v1_forum_query_service_pb2_grpc
from acme.forecasting.v1 import demand_forecast_query_service_pb2 as forecasting_v1_demand_forecast_query_service_pb2
from acme.forecasting.v1 import (
    demand_forecast_query_service_pb2_grpc as forecasting_v1_demand_forecast_query_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_workflow_service_pb2 as lineage_v1_lineage_edge_workflow_service_pb2
from acme.lineage.v1 import lineage_edge_workflow_service_pb2_grpc as lineage_v1_lineage_edge_workflow_service_pb2_grpc
from acme.sponsorships.v1 import sponsor_service_pb2 as sponsorships_v1_sponsor_service_pb2
from acme.sponsorships.v1 import sponsor_service_pb2_grpc as sponsorships_v1_sponsor_service_pb2_grpc
from acme.sponsorships.v1 import sponsorships_pb2 as sponsorships_v1_sponsorships_pb2

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CopyLineageEdgeWorkflowIdRecord:
    """What copy_lineage_edge_workflow_id keeps of each RetryLineageEdgeWorkflow response."""

    correlation_id: str
    message: str
    result_message: str


class CopyLineageEdgeWorkflowIdSink(Protocol):
    """Where copy_lineage_edge_workflow_id hands each record."""

    async def write(self, record: CopyLineageEdgeWorkflowIdRecord) -> None: ...


class CopyLineageEdgeWorkflowIdDemandForecastQuery:
    """Writes records to acme.forecasting.v1.DemandForecastQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_query_service_pb2_grpc.DemandForecastQueryServiceStub(channel)

    async def write(self, record: CopyLineageEdgeWorkflowIdRecord) -> None:
        await self.stub.LookupDemandForecast(
            forecasting_v1_demand_forecast_query_service_pb2.LookupDemandForecastRequest(
                demand_forecast_id=record.correlation_id,
            ),
            timeout=5,
        )


class CopyLineageEdgeWorkflowIdSponsor:
    """Sends records to acme.sponsorships.v1.SponsorService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = sponsorships_v1_sponsor_service_pb2_grpc.SponsorServiceStub(channel)

    async def write(self, record: CopyLineageEdgeWorkflowIdRecord) -> None:
        await self.stub.CloneSponsor(
            sponsorships_v1_sponsor_service_pb2.CloneSponsorRequest(
                sponsor=sponsorships_v1_sponsorships_pb2.Sponsor(sponsor_id=record.correlation_id),
            ),
            timeout=5,
        )


class CopyLineageEdgeWorkflowIdForumQuery:
    """Hands records to acme.community.v1.ForumQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = community_v1_forum_query_service_pb2_grpc.ForumQueryServiceStub(channel)

    async def write(self, record: CopyLineageEdgeWorkflowIdRecord) -> None:
        await self.stub.LookupForum(
            community_v1_forum_query_service_pb2.LookupForumRequest(
                forum_id=record.correlation_id,
            ),
            timeout=5,
        )


class CopyLineageEdgeWorkflowIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: CopyLineageEdgeWorkflowIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def copy_lineage_edge_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeWorkflowService/RetryLineageEdgeWorkflow and hands what it keeps to the sink
    of its kind.
    """
    upstream = lineage_v1_lineage_edge_workflow_service_pb2_grpc.LineageEdgeWorkflowServiceStub(channel)
    response = await upstream.RetryLineageEdgeWorkflow(
        lineage_v1_lineage_edge_workflow_service_pb2.RetryLineageEdgeWorkflowRequest(reason="primary-copy-lineage-edge-workflow-id"),
        timeout=5,
    )
    item = CopyLineageEdgeWorkflowIdRecord(
        correlation_id=response.lineage_edge.correlation_id,
        message=normalize(response.outcome.message),
        result_message=normalize(response.result.message),
    )
    await dispatch_copy_lineage_edge_workflow_id(channel, "sponsor", item)


async def dispatch_copy_lineage_edge_workflow_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: CopyLineageEdgeWorkflowIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = CopyLineageEdgeWorkflowIdLogOnly().write
    if kind == "demand-forecast-query":
        write = CopyLineageEdgeWorkflowIdDemandForecastQuery(channel).write
    elif kind == "sponsor":
        write = CopyLineageEdgeWorkflowIdSponsor(channel).write
    elif kind == "forum-query":
        write = CopyLineageEdgeWorkflowIdForumQuery(channel).write
    await write(record)
