"""Backfill forum message: reads acme.community.v1.ForumQueryService/LookupForum and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_service_pb2 as appointments_v1_appointment_service_pb2
from acme.appointments.v1 import appointment_service_pb2_grpc as appointments_v1_appointment_service_pb2_grpc
from acme.appointments.v1 import appointments_pb2 as appointments_v1_appointments_pb2
from acme.broadcasts.v1 import broadcast_query_service_pb2 as broadcasts_v1_broadcast_query_service_pb2
from acme.broadcasts.v1 import broadcast_query_service_pb2_grpc as broadcasts_v1_broadcast_query_service_pb2_grpc
from acme.community.v1 import forum_query_service_pb2 as community_v1_forum_query_service_pb2
from acme.community.v1 import forum_query_service_pb2_grpc as community_v1_forum_query_service_pb2_grpc
from acme.modelregistry.v1 import deployment_workflow_service_pb2 as modelregistry_v1_deployment_workflow_service_pb2
from acme.modelregistry.v1 import (
    deployment_workflow_service_pb2_grpc as modelregistry_v1_deployment_workflow_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillForumMessageRecord:
    """What backfill_forum_message keeps of each LookupForum response."""

    message: str
    correlation_id: str


class BackfillForumMessageDestination(Protocol):
    """Where backfill_forum_message hands each record."""

    async def apply(self, record: BackfillForumMessageRecord) -> None: ...


class BackfillForumMessageBroadcastQuery:
    """Passes records to acme.broadcasts.v1.BroadcastQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = broadcasts_v1_broadcast_query_service_pb2_grpc.BroadcastQueryServiceStub(channel)

    async def apply(self, record: BackfillForumMessageRecord) -> None:
        await self.stub.SummarizeBroadcasts(
            broadcasts_v1_broadcast_query_service_pb2.SummarizeBroadcastsRequest(
                details=broadcasts_v1_broadcast_query_service_pb2.SummarizeBroadcastsRequest.Details(
                    format=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class BackfillForumMessageAppointment:
    """Writes records to acme.appointments.v1.AppointmentService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = appointments_v1_appointment_service_pb2_grpc.AppointmentServiceStub(channel)

    async def apply(self, record: BackfillForumMessageRecord) -> None:
        await self.stub.UpdateAppointment(
            appointments_v1_appointment_service_pb2.UpdateAppointmentRequest(
                appointment=appointments_v1_appointments_pb2.Appointment(
                    title=record.correlation_id,
                    appointment_id=record.message,
                ),
            ),
            timeout=5,
        )


class BackfillForumMessageDeploymentWorkflow:
    """Hands records to acme.modelregistry.v1.DeploymentWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_workflow_service_pb2_grpc.DeploymentWorkflowServiceStub(channel)

    @retry_transient
    async def apply(self, record: BackfillForumMessageRecord) -> None:
        await self.stub.SignalDeploymentWorkflow(
            modelregistry_v1_deployment_workflow_service_pb2.SignalDeploymentWorkflowRequest(
                deployment_id=record.correlation_id,
                details=modelregistry_v1_deployment_workflow_service_pb2.SignalDeploymentWorkflowRequest.Details(
                    step=record.message,
                ),
            ),
            timeout=5,
        )


async def backfill_forum_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.community.v1.ForumQueryService/LookupForum and hands what it keeps to the sink of its kind."""
    reader = community_v1_forum_query_service_pb2_grpc.ForumQueryServiceStub(channel)
    got = await reader.LookupForum(
        community_v1_forum_query_service_pb2.LookupForumRequest(forum_id="current-backfill-forum-message"),
        timeout=5,
    )
    row = BackfillForumMessageRecord(
        message=got.result.message,
        correlation_id=got.result.correlation_id,
    )
    sinks: dict[str, BackfillForumMessageDestination] = {
        "broadcast-query": BackfillForumMessageBroadcastQuery(channel),
        "appointment": BackfillForumMessageAppointment(channel),
        "deployment-workflow": BackfillForumMessageDeploymentWorkflow(channel),
    }
    sink = sinks.get(os.environ.get("BACKFILL_FORUM_MESSAGE_TARGET", ""))
    if sink is None:
        return
    await sink.apply(row)
