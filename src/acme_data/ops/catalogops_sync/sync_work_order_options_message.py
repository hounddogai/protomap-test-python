"""Sync work order options message: reads acme.maintenance.v1.WorkOrderCalculationService/CompareWorkOrderOptions
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import data_share_workflow_service_pb2 as datahub_v1_data_share_workflow_service_pb2
from acme.datahub.v1 import data_share_workflow_service_pb2_grpc as datahub_v1_data_share_workflow_service_pb2_grpc
from acme.maintenance.v1 import work_order_calculation_service_pb2 as maintenance_v1_work_order_calculation_service_pb2
from acme.maintenance.v1 import (
    work_order_calculation_service_pb2_grpc as maintenance_v1_work_order_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2 as recommendations_v1_interaction_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_calculation_service_pb2_grpc as recommendations_v1_interaction_calculation_service_pb2_grpc,
)
from acme.tours.v1 import tour_query_service_pb2 as tours_v1_tour_query_service_pb2
from acme.tours.v1 import tour_query_service_pb2_grpc as tours_v1_tour_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncWorkOrderOptionsMessageRecord:
    """What sync_work_order_options_message keeps of each CompareWorkOrderOptions response."""

    message: str
    status: str
    work_order_id: str


class SyncWorkOrderOptionsMessageTarget(Protocol):
    """Where sync_work_order_options_message hands each record."""

    async def send(self, record: SyncWorkOrderOptionsMessageRecord) -> None: ...


class SyncWorkOrderOptionsMessageDataShareWorkflow:
    """Hands records to acme.datahub.v1.DataShareWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_workflow_service_pb2_grpc.DataShareWorkflowServiceStub(channel)

    async def send(self, record: SyncWorkOrderOptionsMessageRecord) -> None:
        await self.stub.ListDataShareWorkflows(
            datahub_v1_data_share_workflow_service_pb2.ListDataShareWorkflowsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.work_order_id),
                order_by=record.status,
                filter=datahub_v1_data_share_workflow_service_pb2.ListDataShareWorkflowsRequest.Filter(
                    query=record.message,
                ),
            ),
            timeout=10,
        )


class SyncWorkOrderOptionsMessageTourQuery:
    """Passes records to acme.tours.v1.TourQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = tours_v1_tour_query_service_pb2_grpc.TourQueryServiceStub(channel)

    async def send(self, record: SyncWorkOrderOptionsMessageRecord) -> None:
        await self.stub.FindTours(
            tours_v1_tour_query_service_pb2.FindToursRequest(
                filter=tours_v1_tour_query_service_pb2.FindToursRequest.Filter(
                    query=record.message,
                    region=record.status,
                ),
            ),
            timeout=10,
        )


class SyncWorkOrderOptionsMessageInteractionCalculation:
    """Sends records to acme.recommendations.v1.InteractionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_calculation_service_pb2_grpc.InteractionCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def send(self, record: SyncWorkOrderOptionsMessageRecord) -> None:
        await self.stub.CompareInteractionOptions(
            recommendations_v1_interaction_calculation_service_pb2.CompareInteractionOptionsRequest(
                interaction_id=record.status,
                details=recommendations_v1_interaction_calculation_service_pb2.CompareInteractionOptionsRequest.Details(
                    currency_code=record.message,
                ),
            ),
            timeout=10,
        )


async def sync_work_order_options_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.maintenance.v1.WorkOrderCalculationService/CompareWorkOrderOptions and hands what it keeps to the
    sink of its kind.
    """
    origin = maintenance_v1_work_order_calculation_service_pb2_grpc.WorkOrderCalculationServiceStub(channel)
    found = await origin.CompareWorkOrderOptions(
        maintenance_v1_work_order_calculation_service_pb2.CompareWorkOrderOptionsRequest(work_order_id="live-sync-work-order-options-message"),
        timeout=10,
    )
    row = SyncWorkOrderOptionsMessageRecord(
        message=found.result.message,
        status=normalize(found.result.status),
        work_order_id=found.work_order.work_order_id,
    )
    sinks: dict[str, SyncWorkOrderOptionsMessageTarget] = {
        "data-share-workflow": SyncWorkOrderOptionsMessageDataShareWorkflow(channel),
        "tour-query": SyncWorkOrderOptionsMessageTourQuery(channel),
        "interaction-calculation": SyncWorkOrderOptionsMessageInteractionCalculation(channel),
    }
    sink = sinks.get(os.environ.get("SYNC_WORK_ORDER_OPTIONS_MESSAGE_TARGET", ""))
    if sink is None:
        return
    await sink.send(row)
