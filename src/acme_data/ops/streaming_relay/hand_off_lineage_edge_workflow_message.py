"""Hand off lineage edge workflow message: reads
acme.lineage.v1.LineageEdgeWorkflowService/SignalLineageEdgeWorkflow and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.campaigns.v1 import marketing_campaign_query_service_pb2 as campaigns_v1_marketing_campaign_query_service_pb2
from acme.campaigns.v1 import (
    marketing_campaign_query_service_pb2_grpc as campaigns_v1_marketing_campaign_query_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_workflow_service_pb2 as lineage_v1_lineage_edge_workflow_service_pb2
from acme.lineage.v1 import lineage_edge_workflow_service_pb2_grpc as lineage_v1_lineage_edge_workflow_service_pb2_grpc
from acme.secrets.v1 import secret_service_pb2 as secrets_v1_secret_service_pb2
from acme.secrets.v1 import secret_service_pb2_grpc as secrets_v1_secret_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffLineageEdgeWorkflowMessageRecord:
    """What hand_off_lineage_edge_workflow_message keeps of each SignalLineageEdgeWorkflow response."""

    message: str
    outcome_message: str
    correlation_id: str
    lineage_edge_id: str


class HandOffLineageEdgeWorkflowMessageTarget(Protocol):
    """Where hand_off_lineage_edge_workflow_message hands each record."""

    async def forward(self, record: HandOffLineageEdgeWorkflowMessageRecord) -> None: ...


class HandOffLineageEdgeWorkflowMessageSecret:
    """Sends records to acme.secrets.v1.SecretService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = secrets_v1_secret_service_pb2_grpc.SecretServiceStub(channel)

    @retry_transient
    async def forward(self, record: HandOffLineageEdgeWorkflowMessageRecord) -> None:
        await self.stub.GetSecret(secrets_v1_secret_service_pb2.GetSecretRequest(secret_id=record.message), timeout=10)


class HandOffLineageEdgeWorkflowMessageMarketingCampaignQuery:
    """Writes records to acme.campaigns.v1.MarketingCampaignQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = campaigns_v1_marketing_campaign_query_service_pb2_grpc.MarketingCampaignQueryServiceStub(channel)

    async def forward(self, record: HandOffLineageEdgeWorkflowMessageRecord) -> None:
        await self.stub.PeekMarketingCampaign(
            campaigns_v1_marketing_campaign_query_service_pb2.PeekMarketingCampaignRequest(
                marketing_campaign_id=record.correlation_id,
            ),
            timeout=10,
        )


async def hand_off_lineage_edge_workflow_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeWorkflowService/SignalLineageEdgeWorkflow and hands what it keeps to the
    sink of its kind.
    """
    upstream = lineage_v1_lineage_edge_workflow_service_pb2_grpc.LineageEdgeWorkflowServiceStub(channel)
    got = await upstream.SignalLineageEdgeWorkflow(
        lineage_v1_lineage_edge_workflow_service_pb2.SignalLineageEdgeWorkflowRequest(reason="default-hand-off-lineage-edge-workflow-message"),
        timeout=10,
    )
    row = HandOffLineageEdgeWorkflowMessageRecord(
        message=got.result.message,
        outcome_message=got.outcome.message,
        correlation_id=normalize(got.lineage_edge.correlation_id),
        lineage_edge_id=got.lineage_edge.lineage_edge_id,
    )
    sinks: dict[str, HandOffLineageEdgeWorkflowMessageTarget] = {
        "secret": HandOffLineageEdgeWorkflowMessageSecret(channel),
        "marketing-campaign-query": HandOffLineageEdgeWorkflowMessageMarketingCampaignQuery(channel),
    }
    await route_hand_off_lineage_edge_workflow_message(row, "secret", sinks)


async def route_hand_off_lineage_edge_workflow_message(
    record: HandOffLineageEdgeWorkflowMessageRecord,
    kind: str,
    sinks: dict[str,
    HandOffLineageEdgeWorkflowMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].forward(record)
