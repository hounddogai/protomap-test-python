"""Mirror workspace subject: reads acme.datahub.v1.WorkspaceApprovalService/RecallWorkspace and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.billing.v1 import billing_account_service_pb2 as billing_v1_billing_account_service_pb2
from acme.billing.v1 import billing_account_service_pb2_grpc as billing_v1_billing_account_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import customer_approval_service_pb2 as customers_v1_customer_approval_service_pb2
from acme.customers.v1 import customer_approval_service_pb2_grpc as customers_v1_customer_approval_service_pb2_grpc
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.customers.v1 import preference_reporting_service_pb2 as customers_v1_preference_reporting_service_pb2
from acme.customers.v1 import (
    preference_reporting_service_pb2_grpc as customers_v1_preference_reporting_service_pb2_grpc,
)
from acme.datahub.v1 import workspace_approval_service_pb2 as datahub_v1_workspace_approval_service_pb2
from acme.datahub.v1 import workspace_approval_service_pb2_grpc as datahub_v1_workspace_approval_service_pb2_grpc
from acme.metrics.v1 import dashboard_sync_service_pb2 as metrics_v1_dashboard_sync_service_pb2
from acme.metrics.v1 import dashboard_sync_service_pb2_grpc as metrics_v1_dashboard_sync_service_pb2_grpc
from acme.metrics.v1 import metrics_pb2 as metrics_v1_metrics_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorWorkspaceSubjectRecord:
    """What mirror_workspace_subject keeps of each RecallWorkspace response."""

    subject: str
    status: str


class MirrorWorkspaceSubjectTarget(Protocol):
    """Where mirror_workspace_subject hands each record."""

    async def push(self, record: MirrorWorkspaceSubjectRecord) -> None: ...


class MirrorWorkspaceSubjectCustomerApproval:
    """Writes records to acme.customers.v1.CustomerApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_approval_service_pb2_grpc.CustomerApprovalServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorWorkspaceSubjectRecord) -> None:
        await self.stub.SubmitCustomer(
            customers_v1_customer_approval_service_pb2.SubmitCustomerRequest(
                customer=customers_v1_customers_pb2.Customer(customer_id=record.subject),
                reason=record.status,
            ),
            timeout=15,
        )


class MirrorWorkspaceSubjectDashboardSync:
    """Sends records to acme.metrics.v1.DashboardSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_sync_service_pb2_grpc.DashboardSyncServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorWorkspaceSubjectRecord) -> None:
        await self.stub.PullDashboards(
            metrics_v1_dashboard_sync_service_pb2.PullDashboardsRequest(
                dashboard=metrics_v1_metrics_pb2.Dashboard(number=record.subject, dashboard_id=record.status),
            ),
            timeout=15,
        )


class MirrorWorkspaceSubjectBillingAccount:
    """Sends records to acme.billing.v1.BillingAccountService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = billing_v1_billing_account_service_pb2_grpc.BillingAccountServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorWorkspaceSubjectRecord) -> None:
        await self.stub.GetBillingAccount(
            billing_v1_billing_account_service_pb2.GetBillingAccountRequest(
                billing_account_id=record.subject,
            ),
            timeout=15,
        )


class MirrorWorkspaceSubjectPreferenceReporting:
    """Sends records to acme.customers.v1.PreferenceReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_reporting_service_pb2_grpc.PreferenceReportingServiceStub(channel)

    async def push(self, record: MirrorWorkspaceSubjectRecord) -> None:
        await self.stub.ListPreferenceReports(
            customers_v1_preference_reporting_service_pb2.ListPreferenceReportsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
                filter=customers_v1_preference_reporting_service_pb2.ListPreferenceReportsRequest.Filter(
                    owner_id=record.subject,
                ),
            ),
            timeout=15,
        )


async def mirror_workspace_subject(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.WorkspaceApprovalService/RecallWorkspace and hands what it keeps to the sink of its
    kind.
    """
    origin = datahub_v1_workspace_approval_service_pb2_grpc.WorkspaceApprovalServiceStub(channel)
    found = await origin.RecallWorkspace(
        datahub_v1_workspace_approval_service_pb2.RecallWorkspaceRequest(workspace_id="nightly-mirror-workspace-subject"),
        timeout=15,
    )
    entry = MirrorWorkspaceSubjectRecord(
        subject=found.workspace.subject,
        status=found.outcome.status,
    )
    sinks: dict[str, MirrorWorkspaceSubjectTarget] = {
        "customer-approval": MirrorWorkspaceSubjectCustomerApproval(channel),
        "dashboard-sync": MirrorWorkspaceSubjectDashboardSync(channel),
        "billing-account": MirrorWorkspaceSubjectBillingAccount(channel),
        "preference-reporting": MirrorWorkspaceSubjectPreferenceReporting(channel),
    }
    for kind, sink in sinks.items():
        if kind != "dashboard-sync":
            continue
        await sink.push(entry)
