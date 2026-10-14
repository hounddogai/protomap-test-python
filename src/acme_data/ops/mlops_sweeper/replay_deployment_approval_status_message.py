"""Replay deployment approval status message: reads
acme.modelregistry.v1.DeploymentApprovalService/GetDeploymentApprovalStatus and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.banking.v1 import bank_account_query_service_pb2 as banking_v1_bank_account_query_service_pb2
from acme.banking.v1 import bank_account_query_service_pb2_grpc as banking_v1_bank_account_query_service_pb2_grpc
from acme.configuration.v1 import (
    config_set_calculation_service_pb2 as configuration_v1_config_set_calculation_service_pb2,
)
from acme.configuration.v1 import (
    config_set_calculation_service_pb2_grpc as configuration_v1_config_set_calculation_service_pb2_grpc,
)
from acme.helpdesk.v1 import ticket_calculation_service_pb2 as helpdesk_v1_ticket_calculation_service_pb2
from acme.helpdesk.v1 import ticket_calculation_service_pb2_grpc as helpdesk_v1_ticket_calculation_service_pb2_grpc
from acme.modelregistry.v1 import deployment_approval_service_pb2 as modelregistry_v1_deployment_approval_service_pb2
from acme.modelregistry.v1 import (
    deployment_approval_service_pb2_grpc as modelregistry_v1_deployment_approval_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReplayDeploymentApprovalStatusMessageRecord:
    """What replay_deployment_approval_status_message keeps of each GetDeploymentApprovalStatus response."""

    message: str
    status: str


class ReplayDeploymentApprovalStatusMessageDestination(Protocol):
    """Where replay_deployment_approval_status_message hands each record."""

    async def apply(self, record: ReplayDeploymentApprovalStatusMessageRecord) -> None: ...


class ReplayDeploymentApprovalStatusMessageBankAccountQuery:
    """Passes records to acme.banking.v1.BankAccountQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = banking_v1_bank_account_query_service_pb2_grpc.BankAccountQueryServiceStub(channel)

    @retry_transient
    async def apply(self, record: ReplayDeploymentApprovalStatusMessageRecord) -> None:
        await self.stub.SummarizeBankAccounts(
            banking_v1_bank_account_query_service_pb2.SummarizeBankAccountsRequest(
                bank_account_id=record.message,
                details=banking_v1_bank_account_query_service_pb2.SummarizeBankAccountsRequest.Details(
                    format=record.status,
                ),
            ),
            timeout=10,
        )


class ReplayDeploymentApprovalStatusMessageTicketCalculation:
    """Passes records to acme.helpdesk.v1.TicketCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = helpdesk_v1_ticket_calculation_service_pb2_grpc.TicketCalculationServiceStub(channel)

    async def apply(self, record: ReplayDeploymentApprovalStatusMessageRecord) -> None:
        await self.stub.GetTicketRates(
            helpdesk_v1_ticket_calculation_service_pb2.GetTicketRatesRequest(
                ticket_id=record.status,
            ),
            timeout=10,
        )


class ReplayDeploymentApprovalStatusMessageConfigSetCalculation:
    """Writes records to acme.configuration.v1.ConfigSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_calculation_service_pb2_grpc.ConfigSetCalculationServiceStub(channel)

    async def apply(self, record: ReplayDeploymentApprovalStatusMessageRecord) -> None:
        await self.stub.CalculateConfigSet(
            configuration_v1_config_set_calculation_service_pb2.CalculateConfigSetRequest(
                reason=record.status,
            ),
            timeout=10,
        )


class ReplayDeploymentApprovalStatusMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: ReplayDeploymentApprovalStatusMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def replay_deployment_approval_status_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentApprovalService/GetDeploymentApprovalStatus and hands what it keeps to
    the sink of its kind.
    """
    upstream = modelregistry_v1_deployment_approval_service_pb2_grpc.DeploymentApprovalServiceStub(channel)
    reply = await upstream.GetDeploymentApprovalStatus(
        modelregistry_v1_deployment_approval_service_pb2.GetDeploymentApprovalStatusRequest(deployment_id="nightly-replay-deployment-approval-status-message"),
        timeout=10,
    )
    entry = ReplayDeploymentApprovalStatusMessageRecord(
        message=reply.result.message,
        status=reply.result.status,
    )
    await deliver_replay_deployment_approval_status_message(channel, "bank-account-query", entry)


async def deliver_replay_deployment_approval_status_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayDeploymentApprovalStatusMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ReplayDeploymentApprovalStatusMessageDestination
    match kind:
        case "bank-account-query":
            sink = ReplayDeploymentApprovalStatusMessageBankAccountQuery(channel)
        case "ticket-calculation":
            sink = ReplayDeploymentApprovalStatusMessageTicketCalculation(channel)
        case "config-set-calculation":
            sink = ReplayDeploymentApprovalStatusMessageConfigSetCalculation(channel)
        case _:
            sink = ReplayDeploymentApprovalStatusMessageLogOnly()
    await sink.apply(record)
