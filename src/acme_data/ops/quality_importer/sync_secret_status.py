"""Sync secret status: reads acme.secrets.v1.SecretService/CreateSecret and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2 as featurestore_v1_feature_view_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_lifecycle_service_pb2_grpc as featurestore_v1_feature_view_lifecycle_service_pb2_grpc,
)
from acme.secrets.v1 import secret_service_pb2 as secrets_v1_secret_service_pb2
from acme.secrets.v1 import secret_service_pb2_grpc as secrets_v1_secret_service_pb2_grpc
from acme.yards.v1 import yard_calculation_service_pb2 as yards_v1_yard_calculation_service_pb2
from acme.yards.v1 import yard_calculation_service_pb2_grpc as yards_v1_yard_calculation_service_pb2_grpc
from acme.yards.v1 import yards_pb2 as yards_v1_yards_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncSecretStatusRecord:
    """What sync_secret_status keeps of each CreateSecret response."""

    status: str
    currency_code: str
    message: str
    secret_id: str


class SyncSecretStatusSink(Protocol):
    """Where sync_secret_status hands each record."""

    async def write(self, record: SyncSecretStatusRecord) -> None: ...


class SyncSecretStatusFeatureViewLifecycle:
    """Passes records to acme.featurestore.v1.FeatureViewLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_lifecycle_service_pb2_grpc.FeatureViewLifecycleServiceStub(channel)

    @retry_transient
    async def write(self, record: SyncSecretStatusRecord) -> None:
        await self.stub.GetFeatureViewLifecycle(
            featurestore_v1_feature_view_lifecycle_service_pb2.GetFeatureViewLifecycleRequest(
                feature_view_id=record.status,
            ),
            timeout=10,
        )


class SyncSecretStatusYardCalculation:
    """Sends records to acme.yards.v1.YardCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_calculation_service_pb2_grpc.YardCalculationServiceStub(channel)

    async def write(self, record: SyncSecretStatusRecord) -> None:
        await self.stub.QuoteYard(
            yards_v1_yard_calculation_service_pb2.QuoteYardRequest(
                details=yards_v1_yard_calculation_service_pb2.QuoteYardRequest.Details(currency_code=record.status),
                yard=yards_v1_yards_pb2.Yard(name=record.message),
            ),
            timeout=10,
        )


async def sync_secret_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.secrets.v1.SecretService/CreateSecret and hands what it keeps to the sink of its kind."""
    reader = secrets_v1_secret_service_pb2_grpc.SecretServiceStub(channel)
    got = await reader.CreateSecret(
        secrets_v1_secret_service_pb2.CreateSecretRequest(request_id="primary-sync-secret-status"),
        timeout=10,
    )
    entry = SyncSecretStatusRecord(
        status=got.result.status,
        currency_code=got.secret.currency_code,
        message=normalize(got.result.message),
        secret_id=got.secret.secret_id,
    )
    sinks: dict[str, SyncSecretStatusSink] = {
        "feature-view-lifecycle": SyncSecretStatusFeatureViewLifecycle(channel),
        "yard-calculation": SyncSecretStatusYardCalculation(channel),
    }
    sink = sinks.get(os.environ.get("SYNC_SECRET_STATUS_TARGET", ""))
    if sink is None:
        return
    await sink.write(entry)
