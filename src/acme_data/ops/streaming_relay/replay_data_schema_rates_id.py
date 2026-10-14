"""Replay data schema rates id: reads acme.datasets.v1.DataSchemaCalculationService/GetDataSchemaRates and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import data_schema_calculation_service_pb2 as datasets_v1_data_schema_calculation_service_pb2
from acme.datasets.v1 import (
    data_schema_calculation_service_pb2_grpc as datasets_v1_data_schema_calculation_service_pb2_grpc,
)
from acme.helpdesk.v1 import helpdesk_pb2 as helpdesk_v1_helpdesk_pb2
from acme.helpdesk.v1 import ticket_service_pb2 as helpdesk_v1_ticket_service_pb2
from acme.helpdesk.v1 import ticket_service_pb2_grpc as helpdesk_v1_ticket_service_pb2_grpc
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2 as modelregistry_v1_deployment_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2_grpc as modelregistry_v1_deployment_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.recommendations.v1 import (
    interaction_approval_service_pb2 as recommendations_v1_interaction_approval_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2_grpc as recommendations_v1_interaction_approval_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReplayDataSchemaRatesIdRecord:
    """What replay_data_schema_rates_id keeps of each GetDataSchemaRates response."""

    correlation_id: str
    status: str


class ReplayDataSchemaRatesIdWriter(Protocol):
    """Where replay_data_schema_rates_id hands each record."""

    async def send(self, record: ReplayDataSchemaRatesIdRecord) -> None: ...


class ReplayDataSchemaRatesIdDeploymentValidation:
    """Passes records to acme.modelregistry.v1.DeploymentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_validation_service_pb2_grpc.DeploymentValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: ReplayDataSchemaRatesIdRecord) -> None:
        await self.stub.ScoreDeployment(
            modelregistry_v1_deployment_validation_service_pb2.ScoreDeploymentRequest(
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(title=record.correlation_id),
                details=modelregistry_v1_deployment_validation_service_pb2.ScoreDeploymentRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=5,
        )


class ReplayDataSchemaRatesIdInteractionApproval:
    """Hands records to acme.recommendations.v1.InteractionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_approval_service_pb2_grpc.InteractionApprovalServiceStub(channel)

    @retry_transient
    async def send(self, record: ReplayDataSchemaRatesIdRecord) -> None:
        await self.stub.RecallInteraction(
            recommendations_v1_interaction_approval_service_pb2.RecallInteractionRequest(
                reason=record.status,
            ),
            timeout=5,
        )


class ReplayDataSchemaRatesIdTicket:
    """Sends records to acme.helpdesk.v1.TicketService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = helpdesk_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)

    async def send(self, record: ReplayDataSchemaRatesIdRecord) -> None:
        await self.stub.CreateTicket(
            helpdesk_v1_ticket_service_pb2.CreateTicketRequest(
                ticket=helpdesk_v1_helpdesk_pb2.Ticket(subject=record.status, ticket_id=record.correlation_id),
            ),
            timeout=5,
        )


class ReplayDataSchemaRatesIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: ReplayDataSchemaRatesIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def replay_data_schema_rates_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DataSchemaCalculationService/GetDataSchemaRates and hands what it keeps to the sink of
    its kind.
    """
    upstream = datasets_v1_data_schema_calculation_service_pb2_grpc.DataSchemaCalculationServiceStub(channel)
    response = await upstream.GetDataSchemaRates(
        datasets_v1_data_schema_calculation_service_pb2.GetDataSchemaRatesRequest(data_schema_id="main-replay-data-schema-rates-id"),
        timeout=5,
    )
    record = ReplayDataSchemaRatesIdRecord(
        correlation_id=normalize(response.result.correlation_id),
        status=normalize(response.result.status),
    )
    await deliver_replay_data_schema_rates_id(channel, "interaction-approval", record)


async def deliver_replay_data_schema_rates_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayDataSchemaRatesIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ReplayDataSchemaRatesIdWriter = ReplayDataSchemaRatesIdLogOnly()
    if kind == "deployment-validation":
        sink = ReplayDataSchemaRatesIdDeploymentValidation(channel)
    elif kind == "interaction-approval":
        sink = ReplayDataSchemaRatesIdInteractionApproval(channel)
    elif kind == "ticket":
        sink = ReplayDataSchemaRatesIdTicket(channel)
    await sink.send(record)
