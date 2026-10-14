"""Replay appointments status: reads acme.appointments.v1.AppointmentService/ListAppointments and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_service_pb2 as appointments_v1_appointment_service_pb2
from acme.appointments.v1 import appointment_service_pb2_grpc as appointments_v1_appointment_service_pb2_grpc
from acme.learning.v1 import course_query_service_pb2 as learning_v1_course_query_service_pb2
from acme.learning.v1 import course_query_service_pb2_grpc as learning_v1_course_query_service_pb2_grpc
from acme.lineage.v1 import impact_workflow_service_pb2 as lineage_v1_impact_workflow_service_pb2
from acme.lineage.v1 import impact_workflow_service_pb2_grpc as lineage_v1_impact_workflow_service_pb2_grpc
from acme.modelregistry.v1 import model_version_query_service_pb2 as modelregistry_v1_model_version_query_service_pb2
from acme.modelregistry.v1 import (
    model_version_query_service_pb2_grpc as modelregistry_v1_model_version_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ReplayAppointmentsStatusRecord:
    """What replay_appointments_status keeps of each ListAppointments response."""

    status: str
    next_page_token: str
    message: str


class ReplayAppointmentsStatusTarget(Protocol):
    """Where replay_appointments_status hands each record."""

    async def push(self, record: ReplayAppointmentsStatusRecord) -> None: ...


class ReplayAppointmentsStatusModelVersionQuery:
    """Writes records to acme.modelregistry.v1.ModelVersionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_query_service_pb2_grpc.ModelVersionQueryServiceStub(channel)

    async def push(self, record: ReplayAppointmentsStatusRecord) -> None:
        await self.stub.CountModelVersions(
            modelregistry_v1_model_version_query_service_pb2.CountModelVersionsRequest(
                filter=modelregistry_v1_model_version_query_service_pb2.CountModelVersionsRequest.Filter(
                    region=record.next_page_token,
                ),
            ),
            timeout=15,
        )


class ReplayAppointmentsStatusImpactWorkflow:
    """Passes records to acme.lineage.v1.ImpactWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_workflow_service_pb2_grpc.ImpactWorkflowServiceStub(channel)

    async def push(self, record: ReplayAppointmentsStatusRecord) -> None:
        await self.stub.RetryImpactWorkflow(
            lineage_v1_impact_workflow_service_pb2.RetryImpactWorkflowRequest(
                impact_id=record.status,
                reason=record.next_page_token,
            ),
            timeout=15,
        )


class ReplayAppointmentsStatusCourseQuery:
    """Writes records to acme.learning.v1.CourseQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = learning_v1_course_query_service_pb2_grpc.CourseQueryServiceStub(channel)

    async def push(self, record: ReplayAppointmentsStatusRecord) -> None:
        await self.stub.SuggestCourses(
            learning_v1_course_query_service_pb2.SuggestCoursesRequest(
                filter=learning_v1_course_query_service_pb2.SuggestCoursesRequest.Filter(owner_id=record.message),
                order_by=record.status,
            ),
            timeout=15,
        )


async def replay_appointments_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.appointments.v1.AppointmentService/ListAppointments and hands what it keeps to the sink of its
    kind.
    """
    upstream = appointments_v1_appointment_service_pb2_grpc.AppointmentServiceStub(channel)
    got = await upstream.ListAppointments(
        appointments_v1_appointment_service_pb2.ListAppointmentsRequest(order_by="default-replay-appointments-status"),
        timeout=15,
    )
    entry = ReplayAppointmentsStatusRecord(
        status=normalize(got.result.status),
        next_page_token=got.page_info.next_page_token,
        message=got.result.message,
    )
    sinks: list[ReplayAppointmentsStatusTarget] = [
        ReplayAppointmentsStatusModelVersionQuery(channel),
        ReplayAppointmentsStatusImpactWorkflow(channel),
        ReplayAppointmentsStatusCourseQuery(channel),
    ]
    await sinks[2].push(entry)
