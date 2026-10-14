"""Hand off appointment id: reads acme.appointments.v1.AppointmentService/DeleteAppointment and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_service_pb2 as appointments_v1_appointment_service_pb2
from acme.appointments.v1 import appointment_service_pb2_grpc as appointments_v1_appointment_service_pb2_grpc
from acme.datahub.v1 import workspace_integration_service_pb2 as datahub_v1_workspace_integration_service_pb2
from acme.datahub.v1 import workspace_integration_service_pb2_grpc as datahub_v1_workspace_integration_service_pb2_grpc
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2 as forecasting_v1_demand_forecast_workflow_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2_grpc as forecasting_v1_demand_forecast_workflow_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.secrets.v1 import secret_service_pb2 as secrets_v1_secret_service_pb2
from acme.secrets.v1 import secret_service_pb2_grpc as secrets_v1_secret_service_pb2_grpc
from acme.secrets.v1 import secrets_pb2 as secrets_v1_secrets_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HandOffAppointmentIdRecord:
    """What hand_off_appointment_id keeps of each DeleteAppointment response."""

    correlation_id: str
    message: str
    status: str


class HandOffAppointmentIdDestination(Protocol):
    """Where hand_off_appointment_id hands each record."""

    async def send(self, record: HandOffAppointmentIdRecord) -> None: ...


class HandOffAppointmentIdSecret:
    """Writes records to acme.secrets.v1.SecretService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = secrets_v1_secret_service_pb2_grpc.SecretServiceStub(channel)

    async def send(self, record: HandOffAppointmentIdRecord) -> None:
        await self.stub.CreateSecret(
            secrets_v1_secret_service_pb2.CreateSecretRequest(
                secret=secrets_v1_secrets_pb2.Secret(secret_id=record.message),
                request_id=record.correlation_id,
            ),
            timeout=5,
        )


class HandOffAppointmentIdDemandForecastWorkflow:
    """Hands records to acme.forecasting.v1.DemandForecastWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_workflow_service_pb2_grpc.DemandForecastWorkflowServiceStub(channel)

    async def send(self, record: HandOffAppointmentIdRecord) -> None:
        await self.stub.ResumeDemandForecastWorkflow(
            forecasting_v1_demand_forecast_workflow_service_pb2.ResumeDemandForecastWorkflowRequest(
                demand_forecast_id=record.correlation_id,
                details=forecasting_v1_demand_forecast_workflow_service_pb2.ResumeDemandForecastWorkflowRequest.Details(
                    initiated_by=record.message,
                ),
                demand_forecast=forecasting_v1_forecasting_pb2.DemandForecast(notes=record.status),
            ),
            timeout=5,
        )


class HandOffAppointmentIdWorkspaceIntegration:
    """Writes records to acme.datahub.v1.WorkspaceIntegrationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_integration_service_pb2_grpc.WorkspaceIntegrationServiceStub(channel)

    @retry_transient
    async def send(self, record: HandOffAppointmentIdRecord) -> None:
        await self.stub.AcknowledgeWorkspaceEvent(
            datahub_v1_workspace_integration_service_pb2.AcknowledgeWorkspaceEventRequest(
                reason=record.correlation_id,
                details=datahub_v1_workspace_integration_service_pb2.AcknowledgeWorkspaceEventRequest.Details(
                    endpoint=record.status,
                ),
            ),
            timeout=5,
        )


class HandOffAppointmentIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: HandOffAppointmentIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def hand_off_appointment_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.appointments.v1.AppointmentService/DeleteAppointment and hands what it keeps to the sink of its
    kind.
    """
    reader = appointments_v1_appointment_service_pb2_grpc.AppointmentServiceStub(channel)
    response = await reader.DeleteAppointment(
        appointments_v1_appointment_service_pb2.DeleteAppointmentRequest(etag="default-hand-off-appointment-id"),
        timeout=5,
    )
    entry = HandOffAppointmentIdRecord(
        correlation_id=normalize(response.result.correlation_id),
        message=response.result.message,
        status=response.result.status,
    )
    await deliver_hand_off_appointment_id(channel, "workspace-integration", entry)


async def deliver_hand_off_appointment_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffAppointmentIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: HandOffAppointmentIdDestination = HandOffAppointmentIdLogOnly()
    if kind == "secret":
        sink = HandOffAppointmentIdSecret(channel)
    elif kind == "demand-forecast-workflow":
        sink = HandOffAppointmentIdDemandForecastWorkflow(channel)
    elif kind == "workspace-integration":
        sink = HandOffAppointmentIdWorkspaceIntegration(channel)
    await sink.send(record)
