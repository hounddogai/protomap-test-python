"""Push model version workflow status: reads
acme.modelregistry.v1.ModelVersionWorkflowService/AdvanceModelVersionWorkflow and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import anomaly_approval_service_pb2 as anomalies_v1_anomaly_approval_service_pb2
from acme.anomalies.v1 import anomaly_approval_service_pb2_grpc as anomalies_v1_anomaly_approval_service_pb2_grpc
from acme.identity.v1 import identity_pb2 as identity_v1_identity_pb2
from acme.identity.v1 import user_validation_service_pb2 as identity_v1_user_validation_service_pb2
from acme.identity.v1 import user_validation_service_pb2_grpc as identity_v1_user_validation_service_pb2_grpc
from acme.metrics.v1 import dashboard_admin_service_pb2 as metrics_v1_dashboard_admin_service_pb2
from acme.metrics.v1 import dashboard_admin_service_pb2_grpc as metrics_v1_dashboard_admin_service_pb2_grpc
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2 as modelregistry_v1_model_version_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2_grpc as modelregistry_v1_model_version_workflow_service_pb2_grpc,
)
from acme.ratelimiting.v1 import rate_limit_query_service_pb2 as ratelimiting_v1_rate_limit_query_service_pb2
from acme.ratelimiting.v1 import rate_limit_query_service_pb2_grpc as ratelimiting_v1_rate_limit_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushModelVersionWorkflowStatusRecord:
    """What push_model_version_workflow_status keeps of each AdvanceModelVersionWorkflow response."""

    status: str
    outcome_status: str
    source: str


class PushModelVersionWorkflowStatusTarget(Protocol):
    """Where push_model_version_workflow_status hands each record."""

    async def forward(self, record: PushModelVersionWorkflowStatusRecord) -> None: ...


class PushModelVersionWorkflowStatusRateLimitQuery:
    """Sends records to acme.ratelimiting.v1.RateLimitQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_query_service_pb2_grpc.RateLimitQueryServiceStub(channel)

    async def forward(self, record: PushModelVersionWorkflowStatusRecord) -> None:
        await self.stub.LookupRateLimit(
            ratelimiting_v1_rate_limit_query_service_pb2.LookupRateLimitRequest(
                rate_limit_id=record.source,
            ),
            timeout=5,
        )


class PushModelVersionWorkflowStatusUserValidation:
    """Hands records to acme.identity.v1.UserValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = identity_v1_user_validation_service_pb2_grpc.UserValidationServiceStub(channel)

    @retry_transient
    async def forward(self, record: PushModelVersionWorkflowStatusRecord) -> None:
        await self.stub.ValidateUser(
            identity_v1_user_validation_service_pb2.ValidateUserRequest(
                user=identity_v1_identity_pb2.User(user_id=record.status),
            ),
            timeout=5,
        )


class PushModelVersionWorkflowStatusDashboardAdmin:
    """Writes records to acme.metrics.v1.DashboardAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_admin_service_pb2_grpc.DashboardAdminServiceStub(channel)

    async def forward(self, record: PushModelVersionWorkflowStatusRecord) -> None:
        await self.stub.RestoreDashboard(
            metrics_v1_dashboard_admin_service_pb2.RestoreDashboardRequest(
                dashboard_id=record.source,
            ),
            timeout=5,
        )


class PushModelVersionWorkflowStatusAnomalyApproval:
    """Passes records to acme.anomalies.v1.AnomalyApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_approval_service_pb2_grpc.AnomalyApprovalServiceStub(channel)

    @retry_transient
    async def forward(self, record: PushModelVersionWorkflowStatusRecord) -> None:
        await self.stub.ApproveAnomaly(
            anomalies_v1_anomaly_approval_service_pb2.ApproveAnomalyRequest(
                anomaly_id=record.outcome_status,
                anomaly=anomalies_v1_anomalies_pb2.Anomaly(anomaly_id=record.source),
            ),
            timeout=5,
        )


class PushModelVersionWorkflowStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: PushModelVersionWorkflowStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def push_model_version_workflow_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionWorkflowService/AdvanceModelVersionWorkflow and hands what it keeps
    to the sink of its kind.
    """
    reader = modelregistry_v1_model_version_workflow_service_pb2_grpc.ModelVersionWorkflowServiceStub(channel)
    found = await reader.AdvanceModelVersionWorkflow(
        modelregistry_v1_model_version_workflow_service_pb2.AdvanceModelVersionWorkflowRequest(reason="nightly-push-model-version-workflow-status"),
        timeout=5,
    )
    entry = PushModelVersionWorkflowStatusRecord(
        status=found.result.status,
        outcome_status=normalize(found.outcome.status),
        source=found.model_version.source,
    )
    await dispatch_push_model_version_workflow_status(channel, "user-validation", entry)


async def dispatch_push_model_version_workflow_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushModelVersionWorkflowStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PushModelVersionWorkflowStatusLogOnly().forward
    if kind == "rate-limit-query":
        write = PushModelVersionWorkflowStatusRateLimitQuery(channel).forward
    elif kind == "user-validation":
        write = PushModelVersionWorkflowStatusUserValidation(channel).forward
    elif kind == "dashboard-admin":
        write = PushModelVersionWorkflowStatusDashboardAdmin(channel).forward
    elif kind == "anomaly-approval":
        write = PushModelVersionWorkflowStatusAnomalyApproval(channel).forward
    await write(record)
