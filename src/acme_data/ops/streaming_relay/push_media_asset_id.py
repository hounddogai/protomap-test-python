"""Push media asset id: reads acme.media.v1.MediaAssetCalculationService/EstimateMediaAsset and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import data_share_reporting_service_pb2 as datahub_v1_data_share_reporting_service_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2_grpc as datahub_v1_data_share_reporting_service_pb2_grpc
from acme.datasets.v1 import data_schema_calculation_service_pb2 as datasets_v1_data_schema_calculation_service_pb2
from acme.datasets.v1 import (
    data_schema_calculation_service_pb2_grpc as datasets_v1_data_schema_calculation_service_pb2_grpc,
)
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.featurestore.v1 import entity_workflow_service_pb2 as featurestore_v1_entity_workflow_service_pb2
from acme.featurestore.v1 import entity_workflow_service_pb2_grpc as featurestore_v1_entity_workflow_service_pb2_grpc
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushMediaAssetIdRecord:
    """What push_media_asset_id keeps of each EstimateMediaAsset response."""

    correlation_id: str
    message: str
    currency_code: str
    name: str


class PushMediaAssetIdWriter(Protocol):
    """Where push_media_asset_id hands each record."""

    async def deliver(self, record: PushMediaAssetIdRecord) -> None: ...


class PushMediaAssetIdEntityWorkflow:
    """Passes records to acme.featurestore.v1.EntityWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_workflow_service_pb2_grpc.EntityWorkflowServiceStub(channel)

    @retry_transient
    async def deliver(self, record: PushMediaAssetIdRecord) -> None:
        await self.stub.InspectEntityWorkflow(
            featurestore_v1_entity_workflow_service_pb2.InspectEntityWorkflowRequest(
                entity_id=record.message,
            ),
            timeout=5,
        )


class PushMediaAssetIdDataShareReporting:
    """Sends records to acme.datahub.v1.DataShareReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_reporting_service_pb2_grpc.DataShareReportingServiceStub(channel)

    @retry_transient
    async def deliver(self, record: PushMediaAssetIdRecord) -> None:
        await self.stub.ScheduleDataShareReport(
            datahub_v1_data_share_reporting_service_pb2.ScheduleDataShareReportRequest(
                details=datahub_v1_data_share_reporting_service_pb2.ScheduleDataShareReportRequest.Details(
                    format=record.currency_code,
                ),
            ),
            timeout=5,
        )


class PushMediaAssetIdDataSchemaCalculation:
    """Writes records to acme.datasets.v1.DataSchemaCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_calculation_service_pb2_grpc.DataSchemaCalculationServiceStub(channel)

    async def deliver(self, record: PushMediaAssetIdRecord) -> None:
        await self.stub.RecalculateDataSchemas(
            datasets_v1_data_schema_calculation_service_pb2.RecalculateDataSchemasRequest(
                details=datasets_v1_data_schema_calculation_service_pb2.RecalculateDataSchemasRequest.Details(
                    currency_code=record.currency_code,
                ),
                data_schema_id=record.correlation_id,
                data_schema=datasets_v1_datasets_pb2.DataSchema(parent_id=record.message),
            ),
            timeout=5,
        )


async def push_media_asset_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.media.v1.MediaAssetCalculationService/EstimateMediaAsset and hands what it keeps to the sink of
    its kind.
    """
    origin = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)
    reply = await origin.EstimateMediaAsset(
        media_v1_media_asset_calculation_service_pb2.EstimateMediaAssetRequest(reason="primary-push-media-asset-id"),
        timeout=5,
    )
    item = PushMediaAssetIdRecord(
        correlation_id=reply.result.correlation_id,
        message=reply.result.message,
        currency_code=reply.breakdown.currency_code,
        name=reply.media_asset.name,
    )
    await act_on_push_media_asset_id(channel, "data-schema-calculation", item)


async def act_on_push_media_asset_id(channel: grpc.aio.Channel, kind: str, record: PushMediaAssetIdRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "entity-workflow": lambda: PushMediaAssetIdEntityWorkflow(channel).deliver(record),
        "data-share-reporting": lambda: PushMediaAssetIdDataShareReporting(channel).deliver(record),
        "data-schema-calculation": lambda: PushMediaAssetIdDataSchemaCalculation(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
