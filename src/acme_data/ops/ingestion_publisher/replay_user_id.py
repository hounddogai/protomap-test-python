"""Replay user id: reads acme.identity.v1.UserValidationService/PreviewUser and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.edgegateway.v1 import route_binding_query_service_pb2 as edgegateway_v1_route_binding_query_service_pb2
from acme.edgegateway.v1 import (
    route_binding_query_service_pb2_grpc as edgegateway_v1_route_binding_query_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2 as featurestore_v1_feature_value_workflow_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2_grpc as featurestore_v1_feature_value_workflow_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.identity.v1 import user_validation_service_pb2 as identity_v1_user_validation_service_pb2
from acme.identity.v1 import user_validation_service_pb2_grpc as identity_v1_user_validation_service_pb2_grpc
from acme.modelregistry.v1 import deployment_approval_service_pb2 as modelregistry_v1_deployment_approval_service_pb2
from acme.modelregistry.v1 import (
    deployment_approval_service_pb2_grpc as modelregistry_v1_deployment_approval_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayUserIdRecord:
    """What replay_user_id keeps of each PreviewUser response."""

    user_id: str
    status: str
    result_status: str


class ReplayUserIdWriter(Protocol):
    """Where replay_user_id hands each record."""

    async def push(self, record: ReplayUserIdRecord) -> None: ...


class ReplayUserIdFeatureValueWorkflow:
    """Writes records to acme.featurestore.v1.FeatureValueWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_workflow_service_pb2_grpc.FeatureValueWorkflowServiceStub(channel)

    async def push(self, record: ReplayUserIdRecord) -> None:
        await self.stub.AdvanceFeatureValueWorkflow(
            featurestore_v1_feature_value_workflow_service_pb2.AdvanceFeatureValueWorkflowRequest(
                reason=record.user_id,
                feature_value_id=record.result_status,
                feature_value=featurestore_v1_featurestore_pb2.FeatureValue(kind=record.status),
            ),
            timeout=30,
        )


class ReplayUserIdDeploymentApproval:
    """Hands records to acme.modelregistry.v1.DeploymentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_approval_service_pb2_grpc.DeploymentApprovalServiceStub(channel)

    async def push(self, record: ReplayUserIdRecord) -> None:
        await self.stub.EscalateDeployment(
            modelregistry_v1_deployment_approval_service_pb2.EscalateDeploymentRequest(
                deployment_id=record.result_status,
            ),
            timeout=30,
        )


class ReplayUserIdRouteBindingQuery:
    """Hands records to acme.edgegateway.v1.RouteBindingQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = edgegateway_v1_route_binding_query_service_pb2_grpc.RouteBindingQueryServiceStub(channel)

    @retry_transient
    async def push(self, record: ReplayUserIdRecord) -> None:
        await self.stub.BrowseRouteBindings(
            edgegateway_v1_route_binding_query_service_pb2.BrowseRouteBindingsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
                order_by=record.user_id,
            ),
            timeout=30,
        )


async def replay_user_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.identity.v1.UserValidationService/PreviewUser and hands what it keeps to the sink of its kind."""
    source = identity_v1_user_validation_service_pb2_grpc.UserValidationServiceStub(channel)
    found = await source.PreviewUser(
        identity_v1_user_validation_service_pb2.PreviewUserRequest(user_id="default-replay-user-id"),
        timeout=30,
    )
    record = ReplayUserIdRecord(
        user_id=found.user.user_id,
        status=found.outcome.status,
        result_status=found.result.status,
    )
    sinks: dict[str, ReplayUserIdWriter] = {
        "feature-value-workflow": ReplayUserIdFeatureValueWorkflow(channel),
        "deployment-approval": ReplayUserIdDeploymentApproval(channel),
        "route-binding-query": ReplayUserIdRouteBindingQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "feature-value-workflow":
            continue
        await sink.push(record)
