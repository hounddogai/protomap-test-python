"""Backfill deployment id: reads acme.modelregistry.v1.DeploymentSyncService/PushDeployment and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.configuration.v1 import config_set_service_pb2 as configuration_v1_config_set_service_pb2
from acme.configuration.v1 import config_set_service_pb2_grpc as configuration_v1_config_set_service_pb2_grpc
from acme.configuration.v1 import configuration_pb2 as configuration_v1_configuration_pb2
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.modelregistry.v1 import deployment_sync_service_pb2 as modelregistry_v1_deployment_sync_service_pb2
from acme.modelregistry.v1 import deployment_sync_service_pb2_grpc as modelregistry_v1_deployment_sync_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class BackfillDeploymentIdRecord:
    """What backfill_deployment_id keeps of each PushDeployment response."""

    deployment_id: str
    status: str
    reference_id: str
    correlation_id: str


class BackfillDeploymentIdSink(Protocol):
    """Where backfill_deployment_id hands each record."""

    async def push(self, record: BackfillDeploymentIdRecord) -> None: ...


class BackfillDeploymentIdMediaAssetCalculation:
    """Writes records to acme.media.v1.MediaAssetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)

    async def push(self, record: BackfillDeploymentIdRecord) -> None:
        await self.stub.CalculateMediaAsset(
            media_v1_media_asset_calculation_service_pb2.CalculateMediaAssetRequest(
                media_asset_id=record.status,
            ),
            timeout=30,
        )


class BackfillDeploymentIdConfigSet:
    """Writes records to acme.configuration.v1.ConfigSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_service_pb2_grpc.ConfigSetServiceStub(channel)

    async def push(self, record: BackfillDeploymentIdRecord) -> None:
        await self.stub.UpdateConfigSet(
            configuration_v1_config_set_service_pb2.UpdateConfigSetRequest(
                config_set=configuration_v1_configuration_pb2.ConfigSet(parent_id=record.status),
            ),
            timeout=30,
        )


async def backfill_deployment_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentSyncService/PushDeployment and hands what it keeps to the sink of its
    kind.
    """
    origin = modelregistry_v1_deployment_sync_service_pb2_grpc.DeploymentSyncServiceStub(channel)
    reply = await origin.PushDeployment(
        modelregistry_v1_deployment_sync_service_pb2.PushDeploymentRequest(reason="primary-backfill-deployment-id"),
        timeout=30,
    )
    item = BackfillDeploymentIdRecord(
        deployment_id=reply.deployment.deployment_id,
        status=reply.outcome.status,
        reference_id=normalize(reply.outcome.reference_id),
        correlation_id=reply.result.correlation_id,
    )
    sinks: dict[str, BackfillDeploymentIdSink] = {
        "media-asset-calculation": BackfillDeploymentIdMediaAssetCalculation(channel),
        "config-set": BackfillDeploymentIdConfigSet(channel),
    }
    sink = sinks.get(os.environ.get("BACKFILL_DEPLOYMENT_ID_TARGET", ""))
    if sink is None:
        return
    await sink.push(item)
