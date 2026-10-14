"""Hand off video visit title: reads acme.telehealth.v1.VideoVisitService/GetVideoVisit and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.configuration.v1 import (
    config_set_calculation_service_pb2 as configuration_v1_config_set_calculation_service_pb2,
)
from acme.configuration.v1 import (
    config_set_calculation_service_pb2_grpc as configuration_v1_config_set_calculation_service_pb2_grpc,
)
from acme.configuration.v1 import configuration_pb2 as configuration_v1_configuration_pb2
from acme.ledger.v1 import ledger_account_query_service_pb2 as ledger_v1_ledger_account_query_service_pb2
from acme.ledger.v1 import ledger_account_query_service_pb2_grpc as ledger_v1_ledger_account_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_workflow_service_pb2 as pipelines_v1_pipeline_workflow_service_pb2
from acme.pipelines.v1 import pipeline_workflow_service_pb2_grpc as pipelines_v1_pipeline_workflow_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2
from acme.telehealth.v1 import video_visit_service_pb2 as telehealth_v1_video_visit_service_pb2
from acme.telehealth.v1 import video_visit_service_pb2_grpc as telehealth_v1_video_visit_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffVideoVisitTitleRecord:
    """What hand_off_video_visit_title keeps of each GetVideoVisit response."""

    title: str
    correlation_id: str
    message: str
    video_visit_id: str


class HandOffVideoVisitTitleDestination(Protocol):
    """Where hand_off_video_visit_title hands each record."""

    async def deliver(self, record: HandOffVideoVisitTitleRecord) -> None: ...


class HandOffVideoVisitTitleLedgerAccountQuery:
    """Passes records to acme.ledger.v1.LedgerAccountQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ledger_v1_ledger_account_query_service_pb2_grpc.LedgerAccountQueryServiceStub(channel)

    async def deliver(self, record: HandOffVideoVisitTitleRecord) -> None:
        await self.stub.SuggestLedgerAccounts(
            ledger_v1_ledger_account_query_service_pb2.SuggestLedgerAccountsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
            ),
            timeout=30,
        )


class HandOffVideoVisitTitleConfigSetCalculation:
    """Sends records to acme.configuration.v1.ConfigSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_calculation_service_pb2_grpc.ConfigSetCalculationServiceStub(channel)

    async def deliver(self, record: HandOffVideoVisitTitleRecord) -> None:
        await self.stub.EstimateConfigSet(
            configuration_v1_config_set_calculation_service_pb2.EstimateConfigSetRequest(
                config_set=configuration_v1_configuration_pb2.ConfigSet(
                    config_set_id=record.message,
                    parent_id=record.video_visit_id,
                ),
                config_set_id=record.correlation_id,
            ),
            timeout=30,
        )


class HandOffVideoVisitTitlePipelineWorkflow:
    """Passes records to acme.pipelines.v1.PipelineWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_workflow_service_pb2_grpc.PipelineWorkflowServiceStub(channel)

    @retry_transient
    async def deliver(self, record: HandOffVideoVisitTitleRecord) -> None:
        await self.stub.PausePipelineWorkflow(
            pipelines_v1_pipeline_workflow_service_pb2.PausePipelineWorkflowRequest(
                pipeline_id=record.video_visit_id,
                reason=record.correlation_id,
                pipeline=pipelines_v1_pipelines_pb2.Pipeline(pipeline_id=record.title),
            ),
            timeout=30,
        )


async def hand_off_video_visit_title(channel: grpc.aio.Channel) -> None:
    """Reads acme.telehealth.v1.VideoVisitService/GetVideoVisit and hands what it keeps to the sink of its kind."""
    reader = telehealth_v1_video_visit_service_pb2_grpc.VideoVisitServiceStub(channel)
    response = await reader.GetVideoVisit(
        telehealth_v1_video_visit_service_pb2.GetVideoVisitRequest(video_visit_id="current-hand-off-video-visit-title"),
        timeout=30,
    )
    item = HandOffVideoVisitTitleRecord(
        title=response.video_visit.title,
        correlation_id=normalize(response.result.correlation_id),
        message=response.result.message,
        video_visit_id=response.video_visit.video_visit_id,
    )
    sinks: dict[str, HandOffVideoVisitTitleDestination] = {
        "ledger-account-query": HandOffVideoVisitTitleLedgerAccountQuery(channel),
        "config-set-calculation": HandOffVideoVisitTitleConfigSetCalculation(channel),
        "pipeline-workflow": HandOffVideoVisitTitlePipelineWorkflow(channel),
    }
    for kind, sink in sinks.items():
        if kind != "ledger-account-query":
            continue
        await sink.deliver(item)
