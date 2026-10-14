"""Propagate registered model workflow status: reads
acme.modelregistry.v1.RegisteredModelWorkflowService/RetryRegisteredModelWorkflow and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_validation_service_pb2 as analytics_v1_cohort_validation_service_pb2
from acme.analytics.v1 import cohort_validation_service_pb2_grpc as analytics_v1_cohort_validation_service_pb2_grpc
from acme.datahub.v1 import data_share_approval_service_pb2 as datahub_v1_data_share_approval_service_pb2
from acme.datahub.v1 import data_share_approval_service_pb2_grpc as datahub_v1_data_share_approval_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2 as modelregistry_v1_registered_model_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2_grpc as modelregistry_v1_registered_model_workflow_service_pb2_grpc,
)
from acme.shows.v1 import show_query_service_pb2 as shows_v1_show_query_service_pb2
from acme.shows.v1 import show_query_service_pb2_grpc as shows_v1_show_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateRegisteredModelWorkflowStatusRecord:
    """What propagate_registered_model_workflow_status keeps of each RetryRegisteredModelWorkflow response."""

    status: str
    name: str
    code: str


class PropagateRegisteredModelWorkflowStatusDestination(Protocol):
    """Where propagate_registered_model_workflow_status hands each record."""

    async def send(self, record: PropagateRegisteredModelWorkflowStatusRecord) -> None: ...


class PropagateRegisteredModelWorkflowStatusShowQuery:
    """Passes records to acme.shows.v1.ShowQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shows_v1_show_query_service_pb2_grpc.ShowQueryServiceStub(channel)

    async def send(self, record: PropagateRegisteredModelWorkflowStatusRecord) -> None:
        await self.stub.FindShows(
            shows_v1_show_query_service_pb2.FindShowsRequest(
                filter=shows_v1_show_query_service_pb2.FindShowsRequest.Filter(query=record.status, region=record.code),
                order_by=record.name,
            ),
            timeout=15,
        )


class PropagateRegisteredModelWorkflowStatusCohortValidation:
    """Sends records to acme.analytics.v1.CohortValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_validation_service_pb2_grpc.CohortValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: PropagateRegisteredModelWorkflowStatusRecord) -> None:
        await self.stub.GetCohortRules(
            analytics_v1_cohort_validation_service_pb2.GetCohortRulesRequest(
                cohort_id=record.code,
            ),
            timeout=15,
        )


class PropagateRegisteredModelWorkflowStatusDataShareApproval:
    """Sends records to acme.datahub.v1.DataShareApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_approval_service_pb2_grpc.DataShareApprovalServiceStub(channel)

    @retry_transient
    async def send(self, record: PropagateRegisteredModelWorkflowStatusRecord) -> None:
        await self.stub.CommentDataShareApproval(
            datahub_v1_data_share_approval_service_pb2.CommentDataShareApprovalRequest(
                data_share_id=record.name,
            ),
            timeout=15,
        )


async def propagate_registered_model_workflow_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelWorkflowService/RetryRegisteredModelWorkflow and hands what it
    keeps to the sink of its kind.
    """
    upstream = modelregistry_v1_registered_model_workflow_service_pb2_grpc.RegisteredModelWorkflowServiceStub(channel)
    reply = await upstream.RetryRegisteredModelWorkflow(
        modelregistry_v1_registered_model_workflow_service_pb2.RetryRegisteredModelWorkflowRequest(reason="main-propagate-registered-model-workflow-status"),
        timeout=15,
    )
    row = PropagateRegisteredModelWorkflowStatusRecord(
        status=normalize(reply.outcome.status),
        name=reply.registered_model.name,
        code=normalize(reply.registered_model.code),
    )
    await act_on_propagate_registered_model_workflow_status(channel, "data-share-approval", row)


async def act_on_propagate_registered_model_workflow_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateRegisteredModelWorkflowStatusRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "show-query": lambda: PropagateRegisteredModelWorkflowStatusShowQuery(channel).send(record),
        "cohort-validation": lambda: PropagateRegisteredModelWorkflowStatusCohortValidation(channel).send(record),
        "data-share-approval": lambda: PropagateRegisteredModelWorkflowStatusDataShareApproval(channel).send(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
