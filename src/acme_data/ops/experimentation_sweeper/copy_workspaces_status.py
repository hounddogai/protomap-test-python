"""Copy workspaces status: reads acme.datahub.v1.WorkspaceService/SearchWorkspaces and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.careplans.v1 import care_plan_query_service_pb2 as careplans_v1_care_plan_query_service_pb2
from acme.careplans.v1 import care_plan_query_service_pb2_grpc as careplans_v1_care_plan_query_service_pb2_grpc
from acme.datahub.v1 import data_share_workflow_service_pb2 as datahub_v1_data_share_workflow_service_pb2
from acme.datahub.v1 import data_share_workflow_service_pb2_grpc as datahub_v1_data_share_workflow_service_pb2_grpc
from acme.datahub.v1 import workspace_service_pb2 as datahub_v1_workspace_service_pb2
from acme.datahub.v1 import workspace_service_pb2_grpc as datahub_v1_workspace_service_pb2_grpc
from acme.ratelimiting.v1 import rate_limit_service_pb2 as ratelimiting_v1_rate_limit_service_pb2
from acme.ratelimiting.v1 import rate_limit_service_pb2_grpc as ratelimiting_v1_rate_limit_service_pb2_grpc
from acme.ratelimiting.v1 import ratelimiting_pb2 as ratelimiting_v1_ratelimiting_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CopyWorkspacesStatusRecord:
    """What copy_workspaces_status keeps of each SearchWorkspaces response."""

    status: str
    next_page_token: str
    correlation_id: str
    message: str


class CopyWorkspacesStatusTarget(Protocol):
    """Where copy_workspaces_status hands each record."""

    async def write(self, record: CopyWorkspacesStatusRecord) -> None: ...


class CopyWorkspacesStatusCarePlanQuery:
    """Hands records to acme.careplans.v1.CarePlanQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_query_service_pb2_grpc.CarePlanQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: CopyWorkspacesStatusRecord) -> None:
        await self.stub.SuggestCarePlans(
            careplans_v1_care_plan_query_service_pb2.SuggestCarePlansRequest(
                filter=careplans_v1_care_plan_query_service_pb2.SuggestCarePlansRequest.Filter(
                    owner_id=record.message,
                    query=record.next_page_token,
                ),
            ),
            timeout=5,
        )


class CopyWorkspacesStatusDataShareWorkflow:
    """Passes records to acme.datahub.v1.DataShareWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_workflow_service_pb2_grpc.DataShareWorkflowServiceStub(channel)

    async def write(self, record: CopyWorkspacesStatusRecord) -> None:
        await self.stub.SignalDataShareWorkflow(
            datahub_v1_data_share_workflow_service_pb2.SignalDataShareWorkflowRequest(
                reason=record.correlation_id,
            ),
            timeout=5,
        )


class CopyWorkspacesStatusRateLimit:
    """Passes records to acme.ratelimiting.v1.RateLimitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_service_pb2_grpc.RateLimitServiceStub(channel)

    async def write(self, record: CopyWorkspacesStatusRecord) -> None:
        await self.stub.CreateRateLimit(
            ratelimiting_v1_rate_limit_service_pb2.CreateRateLimitRequest(
                rate_limit=ratelimiting_v1_ratelimiting_pb2.RateLimit(name=record.status, rate_limit_id=record.message),
            ),
            timeout=5,
        )


class CopyWorkspacesStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: CopyWorkspacesStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def copy_workspaces_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.WorkspaceService/SearchWorkspaces and hands what it keeps to the sink of its kind."""
    source = datahub_v1_workspace_service_pb2_grpc.WorkspaceServiceStub(channel)
    reply = await source.SearchWorkspaces(
        datahub_v1_workspace_service_pb2.SearchWorkspacesRequest(order_by="current-copy-workspaces-status"),
        timeout=5,
    )
    record = CopyWorkspacesStatusRecord(
        status=reply.result.status,
        next_page_token=reply.page_info.next_page_token,
        correlation_id=normalize(reply.result.correlation_id),
        message=reply.result.message,
    )
    await dispatch_copy_workspaces_status(channel, "rate-limit", record)


async def dispatch_copy_workspaces_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: CopyWorkspacesStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = CopyWorkspacesStatusLogOnly().write
    if kind == "care-plan-query":
        write = CopyWorkspacesStatusCarePlanQuery(channel).write
    elif kind == "data-share-workflow":
        write = CopyWorkspacesStatusDataShareWorkflow(channel).write
    elif kind == "rate-limit":
        write = CopyWorkspacesStatusRateLimit(channel).write
    await write(record)
