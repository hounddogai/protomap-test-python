"""Backfill fan sessions id: reads acme.fanportal.v1.FanSessionQueryService/ResolveFanSessions and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_query_service_pb2 as analytics_v1_funnel_query_service_pb2
from acme.analytics.v1 import funnel_query_service_pb2_grpc as analytics_v1_funnel_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.configuration.v1 import (
    config_set_calculation_service_pb2 as configuration_v1_config_set_calculation_service_pb2,
)
from acme.configuration.v1 import (
    config_set_calculation_service_pb2_grpc as configuration_v1_config_set_calculation_service_pb2_grpc,
)
from acme.configuration.v1 import configuration_pb2 as configuration_v1_configuration_pb2
from acme.fanportal.v1 import fan_session_query_service_pb2 as fanportal_v1_fan_session_query_service_pb2
from acme.fanportal.v1 import fan_session_query_service_pb2_grpc as fanportal_v1_fan_session_query_service_pb2_grpc
from acme.labeling.v1 import labeling_task_workflow_service_pb2 as labeling_v1_labeling_task_workflow_service_pb2
from acme.labeling.v1 import (
    labeling_task_workflow_service_pb2_grpc as labeling_v1_labeling_task_workflow_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class BackfillFanSessionsIdRecord:
    """What backfill_fan_sessions_id keeps of each ResolveFanSessions response."""

    correlation_id: str
    next_page_token: str
    status: str


class BackfillFanSessionsIdTarget(Protocol):
    """Where backfill_fan_sessions_id hands each record."""

    async def send(self, record: BackfillFanSessionsIdRecord) -> None: ...


class BackfillFanSessionsIdConfigSetCalculation:
    """Passes records to acme.configuration.v1.ConfigSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_calculation_service_pb2_grpc.ConfigSetCalculationServiceStub(channel)

    async def send(self, record: BackfillFanSessionsIdRecord) -> None:
        await self.stub.RecalculateConfigSets(
            configuration_v1_config_set_calculation_service_pb2.RecalculateConfigSetsRequest(
                config_set=configuration_v1_configuration_pb2.ConfigSet(parent_id=record.correlation_id),
                config_set_id=record.status,
            ),
            timeout=30,
        )


class BackfillFanSessionsIdLabelingTaskWorkflow:
    """Sends records to acme.labeling.v1.LabelingTaskWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_workflow_service_pb2_grpc.LabelingTaskWorkflowServiceStub(channel)

    async def send(self, record: BackfillFanSessionsIdRecord) -> None:
        await self.stub.CancelLabelingTaskWorkflow(
            labeling_v1_labeling_task_workflow_service_pb2.CancelLabelingTaskWorkflowRequest(
                reason=record.status,
            ),
            timeout=30,
        )


class BackfillFanSessionsIdFunnelQuery:
    """Hands records to acme.analytics.v1.FunnelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_query_service_pb2_grpc.FunnelQueryServiceStub(channel)

    async def send(self, record: BackfillFanSessionsIdRecord) -> None:
        await self.stub.BrowseFunnels(
            analytics_v1_funnel_query_service_pb2.BrowseFunnelsRequest(
                filter=analytics_v1_funnel_query_service_pb2.BrowseFunnelsRequest.Filter(
                    query=record.correlation_id,
                    owner_id=record.next_page_token,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
            ),
            timeout=30,
        )


async def backfill_fan_sessions_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.fanportal.v1.FanSessionQueryService/ResolveFanSessions and hands what it keeps to the sink of its
    kind.
    """
    origin = fanportal_v1_fan_session_query_service_pb2_grpc.FanSessionQueryServiceStub(channel)
    got = await origin.ResolveFanSessions(
        fanportal_v1_fan_session_query_service_pb2.ResolveFanSessionsRequest(),
        timeout=30,
    )
    row = BackfillFanSessionsIdRecord(
        correlation_id=got.result.correlation_id,
        next_page_token=normalize(got.page_info.next_page_token),
        status=normalize(got.result.status),
    )
    sinks: dict[str, BackfillFanSessionsIdTarget] = {
        "config-set-calculation": BackfillFanSessionsIdConfigSetCalculation(channel),
        "labeling-task-workflow": BackfillFanSessionsIdLabelingTaskWorkflow(channel),
        "funnel-query": BackfillFanSessionsIdFunnelQuery(channel),
    }
    sink = sinks.get(os.environ.get("BACKFILL_FAN_SESSIONS_ID_TARGET", ""))
    if sink is None:
        return
    await sink.send(row)
