"""Carry registered model totals id: reads
acme.modelregistry.v1.RegisteredModelReportingService/CountRegisteredModelTotals and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2 as featurestore_v1_feature_view_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2_grpc as featurestore_v1_feature_view_lifecycle_service_pb2_grpc,
)
from acme.modelregistry.v1 import deployment_sync_service_pb2 as modelregistry_v1_deployment_sync_service_pb2
from acme.modelregistry.v1 import deployment_sync_service_pb2_grpc as modelregistry_v1_deployment_sync_service_pb2_grpc
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2 as modelregistry_v1_registered_model_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2_grpc as modelregistry_v1_registered_model_reporting_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2 as modelregistry_v1_registered_model_sync_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2_grpc as modelregistry_v1_registered_model_sync_service_pb2_grpc,
)


@dataclass(frozen=True)
class CarryRegisteredModelTotalsIdRecord:
    """What carry_registered_model_totals_id keeps of each CountRegisteredModelTotals response."""

    correlation_id: str
    status: str


class CarryRegisteredModelTotalsIdTarget(Protocol):
    """Where carry_registered_model_totals_id hands each record."""

    async def send(self, record: CarryRegisteredModelTotalsIdRecord) -> None: ...


class CarryRegisteredModelTotalsIdRegisteredModelSync:
    """Writes records to acme.modelregistry.v1.RegisteredModelSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_sync_service_pb2_grpc.RegisteredModelSyncServiceStub(channel)

    async def send(self, record: CarryRegisteredModelTotalsIdRecord) -> None:
        await self.stub.PushRegisteredModel(
            modelregistry_v1_registered_model_sync_service_pb2.PushRegisteredModelRequest(
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(code=record.status),
                details=modelregistry_v1_registered_model_sync_service_pb2.PushRegisteredModelRequest.Details(
                    checksum=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class CarryRegisteredModelTotalsIdDeploymentSync:
    """Hands records to acme.modelregistry.v1.DeploymentSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_sync_service_pb2_grpc.DeploymentSyncServiceStub(channel)

    async def send(self, record: CarryRegisteredModelTotalsIdRecord) -> None:
        await self.stub.PullDeployments(
            modelregistry_v1_deployment_sync_service_pb2.PullDeploymentsRequest(
                deployment=modelregistry_v1_modelregistry_pb2.Deployment(
                    title=record.correlation_id,
                    deployment_id=record.status,
                ),
            ),
            timeout=10,
        )


class CarryRegisteredModelTotalsIdFeatureViewLifecycle:
    """Hands records to acme.featurestore.v1.FeatureViewLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_lifecycle_service_pb2_grpc.FeatureViewLifecycleServiceStub(channel)

    async def send(self, record: CarryRegisteredModelTotalsIdRecord) -> None:
        await self.stub.ScheduleFeatureViewExpiry(
            featurestore_v1_feature_view_lifecycle_service_pb2.ScheduleFeatureViewExpiryRequest(
                details=featurestore_v1_feature_view_lifecycle_service_pb2.ScheduleFeatureViewExpiryRequest.Details(
                    initiated_by=record.status,
                ),
                reason=record.correlation_id,
            ),
            timeout=10,
        )


async def carry_registered_model_totals_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelReportingService/CountRegisteredModelTotals and hands what it
    keeps to the sink of its kind.
    """
    source = modelregistry_v1_registered_model_reporting_service_pb2_grpc.RegisteredModelReportingServiceStub(channel)
    got = await source.CountRegisteredModelTotals(
        modelregistry_v1_registered_model_reporting_service_pb2.CountRegisteredModelTotalsRequest(order_by="main-carry-registered-model-totals-id"),
        timeout=10,
    )
    record = CarryRegisteredModelTotalsIdRecord(
        correlation_id=got.result.correlation_id,
        status=got.result.status,
    )
    sinks: dict[str, CarryRegisteredModelTotalsIdTarget] = {
        "registered-model-sync": CarryRegisteredModelTotalsIdRegisteredModelSync(channel),
        "deployment-sync": CarryRegisteredModelTotalsIdDeploymentSync(channel),
        "feature-view-lifecycle": CarryRegisteredModelTotalsIdFeatureViewLifecycle(channel),
    }
    await route_carry_registered_model_totals_id(record, "feature-view-lifecycle", sinks)


async def route_carry_registered_model_totals_id(
    record: CarryRegisteredModelTotalsIdRecord,
    kind: str,
    sinks: dict[str,
    CarryRegisteredModelTotalsIdTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
