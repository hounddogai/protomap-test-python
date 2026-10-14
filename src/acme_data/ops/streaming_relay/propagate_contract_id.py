"""Propagate contract id: reads acme.contracts.v1.ContractService/UpdateContract and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.contracts.v1 import contract_service_pb2 as contracts_v1_contract_service_pb2
from acme.contracts.v1 import contract_service_pb2_grpc as contracts_v1_contract_service_pb2_grpc
from acme.customers.v1 import preference_reporting_service_pb2 as customers_v1_preference_reporting_service_pb2
from acme.customers.v1 import (
    preference_reporting_service_pb2_grpc as customers_v1_preference_reporting_service_pb2_grpc,
)
from acme.datahub.v1 import workspace_notification_service_pb2 as datahub_v1_workspace_notification_service_pb2
from acme.datahub.v1 import (
    workspace_notification_service_pb2_grpc as datahub_v1_workspace_notification_service_pb2_grpc,
)
from acme.metrics.v1 import dashboard_sync_service_pb2 as metrics_v1_dashboard_sync_service_pb2
from acme.metrics.v1 import dashboard_sync_service_pb2_grpc as metrics_v1_dashboard_sync_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateContractIdRecord:
    """What propagate_contract_id keeps of each UpdateContract response."""

    correlation_id: str
    contract_id: str
    notes: str


class PropagateContractIdWriter(Protocol):
    """Where propagate_contract_id hands each record."""

    async def send(self, record: PropagateContractIdRecord) -> None: ...


class PropagateContractIdWorkspaceNotification:
    """Passes records to acme.datahub.v1.WorkspaceNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_notification_service_pb2_grpc.WorkspaceNotificationServiceStub(channel)

    @retry_transient
    async def send(self, record: PropagateContractIdRecord) -> None:
        await self.stub.GetWorkspacePreferences(
            datahub_v1_workspace_notification_service_pb2.GetWorkspacePreferencesRequest(
                workspace_id=record.contract_id,
            ),
            timeout=10,
        )


class PropagateContractIdDashboardSync:
    """Sends records to acme.metrics.v1.DashboardSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_sync_service_pb2_grpc.DashboardSyncServiceStub(channel)

    async def send(self, record: PropagateContractIdRecord) -> None:
        await self.stub.PushDashboard(
            metrics_v1_dashboard_sync_service_pb2.PushDashboardRequest(
                dashboard_id=record.notes,
                details=metrics_v1_dashboard_sync_service_pb2.PushDashboardRequest.Details(
                    resolution=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class PropagateContractIdPreferenceReporting:
    """Sends records to acme.customers.v1.PreferenceReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_reporting_service_pb2_grpc.PreferenceReportingServiceStub(channel)

    async def send(self, record: PropagateContractIdRecord) -> None:
        await self.stub.SchedulePreferenceReport(
            customers_v1_preference_reporting_service_pb2.SchedulePreferenceReportRequest(
                details=customers_v1_preference_reporting_service_pb2.SchedulePreferenceReportRequest.Details(
                    cron=record.correlation_id,
                ),
            ),
            timeout=10,
        )


async def propagate_contract_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.contracts.v1.ContractService/UpdateContract and hands what it keeps to the sink of its kind."""
    upstream = contracts_v1_contract_service_pb2_grpc.ContractServiceStub(channel)
    reply = await upstream.UpdateContract(contracts_v1_contract_service_pb2.UpdateContractRequest(), timeout=10)
    record = PropagateContractIdRecord(
        correlation_id=reply.result.correlation_id,
        contract_id=normalize(reply.contract.contract_id),
        notes=reply.contract.notes,
    )
    sinks: list[PropagateContractIdWriter] = [
        PropagateContractIdWorkspaceNotification(channel),
        PropagateContractIdDashboardSync(channel),
        PropagateContractIdPreferenceReporting(channel),
    ]
    await sinks[1].send(record)
