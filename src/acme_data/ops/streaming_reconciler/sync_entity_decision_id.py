"""Sync entity decision id: reads acme.featurestore.v1.EntityValidationService/ExplainEntityDecision and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import (
    customer_segment_approval_service_pb2 as customers_v1_customer_segment_approval_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2_grpc as customers_v1_customer_segment_approval_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.featureflags.v1 import feature_flag_service_pb2 as featureflags_v1_feature_flag_service_pb2
from acme.featureflags.v1 import feature_flag_service_pb2_grpc as featureflags_v1_feature_flag_service_pb2_grpc
from acme.featurestore.v1 import entity_validation_service_pb2 as featurestore_v1_entity_validation_service_pb2
from acme.featurestore.v1 import (
    entity_validation_service_pb2_grpc as featurestore_v1_entity_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import deployment_approval_service_pb2 as modelregistry_v1_deployment_approval_service_pb2
from acme.modelregistry.v1 import (
    deployment_approval_service_pb2_grpc as modelregistry_v1_deployment_approval_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SyncEntityDecisionIdRecord:
    """What sync_entity_decision_id keeps of each ExplainEntityDecision response."""

    reference_id: str
    status: str
    entity_id: str


class SyncEntityDecisionIdSink(Protocol):
    """Where sync_entity_decision_id hands each record."""

    async def send(self, record: SyncEntityDecisionIdRecord) -> None: ...


class SyncEntityDecisionIdDeploymentApproval:
    """Writes records to acme.modelregistry.v1.DeploymentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_approval_service_pb2_grpc.DeploymentApprovalServiceStub(channel)

    async def send(self, record: SyncEntityDecisionIdRecord) -> None:
        await self.stub.ApproveDeployment(
            modelregistry_v1_deployment_approval_service_pb2.ApproveDeploymentRequest(
                deployment_id=record.status,
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(
                    title=record.entity_id,
                    deployment_id=record.reference_id,
                ),
            ),
            timeout=10,
        )


class SyncEntityDecisionIdFeatureFlag:
    """Sends records to acme.featureflags.v1.FeatureFlagService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_service_pb2_grpc.FeatureFlagServiceStub(channel)

    async def send(self, record: SyncEntityDecisionIdRecord) -> None:
        await self.stub.GetFeatureFlag(
            featureflags_v1_feature_flag_service_pb2.GetFeatureFlagRequest(
                feature_flag_id=record.status,
            ),
            timeout=10,
        )


class SyncEntityDecisionIdCustomerSegmentApproval:
    """Hands records to acme.customers.v1.CustomerSegmentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_approval_service_pb2_grpc.CustomerSegmentApprovalServiceStub(channel)

    async def send(self, record: SyncEntityDecisionIdRecord) -> None:
        await self.stub.EscalateCustomerSegment(
            customers_v1_customer_segment_approval_service_pb2.EscalateCustomerSegmentRequest(
                customer_segment=customers_v1_customers_pb2.CustomerSegment(name=record.entity_id),
                details=customers_v1_customer_segment_approval_service_pb2.EscalateCustomerSegmentRequest.Details(
                    approver_email=record.reference_id,
                    comment=record.status,
                ),
            ),
            timeout=10,
        )


async def sync_entity_decision_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.EntityValidationService/ExplainEntityDecision and hands what it keeps to the sink
    of its kind.
    """
    upstream = featurestore_v1_entity_validation_service_pb2_grpc.EntityValidationServiceStub(channel)
    got = await upstream.ExplainEntityDecision(
        featurestore_v1_entity_validation_service_pb2.ExplainEntityDecisionRequest(reason="primary-sync-entity-decision-id"),
        timeout=10,
    )
    record = SyncEntityDecisionIdRecord(
        reference_id=got.outcome.reference_id,
        status=normalize(got.result.status),
        entity_id=got.entity.entity_id,
    )
    sinks: dict[str, SyncEntityDecisionIdSink] = {
        "deployment-approval": SyncEntityDecisionIdDeploymentApproval(channel),
        "feature-flag": SyncEntityDecisionIdFeatureFlag(channel),
        "customer-segment-approval": SyncEntityDecisionIdCustomerSegmentApproval(channel),
    }
    for kind, sink in sinks.items():
        if kind != "customer-segment-approval":
            continue
        await sink.send(record)
