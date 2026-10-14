"""Route forums status: reads acme.community.v1.ForumQueryService/FindForums and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.community.v1 import forum_query_service_pb2 as community_v1_forum_query_service_pb2
from acme.community.v1 import forum_query_service_pb2_grpc as community_v1_forum_query_service_pb2_grpc
from acme.labeling.v1 import labeling_task_service_pb2 as labeling_v1_labeling_task_service_pb2
from acme.labeling.v1 import labeling_task_service_pb2_grpc as labeling_v1_labeling_task_service_pb2_grpc
from acme.lineage.v1 import lineage_node_workflow_service_pb2 as lineage_v1_lineage_node_workflow_service_pb2
from acme.lineage.v1 import lineage_node_workflow_service_pb2_grpc as lineage_v1_lineage_node_workflow_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteForumsStatusRecord:
    """What route_forums_status keeps of each FindForums response."""

    status: str
    correlation_id: str
    message: str


class RouteForumsStatusWriter(Protocol):
    """Where route_forums_status hands each record."""

    async def forward(self, record: RouteForumsStatusRecord) -> None: ...


class RouteForumsStatusAppointmentQuery:
    """Sends records to acme.appointments.v1.AppointmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)

    async def forward(self, record: RouteForumsStatusRecord) -> None:
        await self.stub.PeekAppointment(
            appointments_v1_appointment_query_service_pb2.PeekAppointmentRequest(
                appointment_id=record.message,
            ),
            timeout=5,
        )


class RouteForumsStatusLineageNodeWorkflow:
    """Sends records to acme.lineage.v1.LineageNodeWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_workflow_service_pb2_grpc.LineageNodeWorkflowServiceStub(channel)

    async def forward(self, record: RouteForumsStatusRecord) -> None:
        await self.stub.CancelLineageNodeWorkflow(
            lineage_v1_lineage_node_workflow_service_pb2.CancelLineageNodeWorkflowRequest(
                details=lineage_v1_lineage_node_workflow_service_pb2.CancelLineageNodeWorkflowRequest.Details(
                    initiated_by=record.correlation_id,
                ),
                lineage_node=lineage_v1_lineage_pb2.LineageNode(lineage_node_id=record.status),
            ),
            timeout=5,
        )


class RouteForumsStatusLabelingTask:
    """Passes records to acme.labeling.v1.LabelingTaskService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_service_pb2_grpc.LabelingTaskServiceStub(channel)

    @retry_transient
    async def forward(self, record: RouteForumsStatusRecord) -> None:
        await self.stub.ListLabelingTasks(
            labeling_v1_labeling_task_service_pb2.ListLabelingTasksRequest(
                filter=labeling_v1_labeling_task_service_pb2.ListLabelingTasksRequest.Filter(
                    query=record.correlation_id,
                    region=record.status,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=5,
        )


class RouteForumsStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: RouteForumsStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def route_forums_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.community.v1.ForumQueryService/FindForums and hands what it keeps to the sink of its kind."""
    source = community_v1_forum_query_service_pb2_grpc.ForumQueryServiceStub(channel)
    found = await source.FindForums(
        community_v1_forum_query_service_pb2.FindForumsRequest(order_by="main-route-forums-status"),
        timeout=5,
    )
    record = RouteForumsStatusRecord(
        status=found.result.status,
        correlation_id=found.result.correlation_id,
        message=normalize(found.result.message),
    )
    await deliver_route_forums_status(channel, "labeling-task", record)


async def deliver_route_forums_status(channel: grpc.aio.Channel, kind: str, record: RouteForumsStatusRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: RouteForumsStatusWriter
    match kind:
        case "appointment-query":
            sink = RouteForumsStatusAppointmentQuery(channel)
        case "lineage-node-workflow":
            sink = RouteForumsStatusLineageNodeWorkflow(channel)
        case "labeling-task":
            sink = RouteForumsStatusLabelingTask(channel)
        case _:
            sink = RouteForumsStatusLogOnly()
    await sink.forward(record)
