"""Export fan session id: reads acme.fanportal.v1.FanSessionQueryService/LookupFanSession and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.drivers.v1 import driver_query_service_pb2 as drivers_v1_driver_query_service_pb2
from acme.drivers.v1 import driver_query_service_pb2_grpc as drivers_v1_driver_query_service_pb2_grpc
from acme.fanportal.v1 import fan_session_query_service_pb2 as fanportal_v1_fan_session_query_service_pb2
from acme.fanportal.v1 import fan_session_query_service_pb2_grpc as fanportal_v1_fan_session_query_service_pb2_grpc
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2 as featureflags_v1_feature_flag_validation_service_pb2,
)
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2_grpc as featureflags_v1_feature_flag_validation_service_pb2_grpc,
)
from acme.featureflags.v1 import featureflags_pb2 as featureflags_v1_featureflags_pb2
from acme.lineage.v1 import lineage_node_lifecycle_service_pb2 as lineage_v1_lineage_node_lifecycle_service_pb2
from acme.lineage.v1 import (
    lineage_node_lifecycle_service_pb2_grpc as lineage_v1_lineage_node_lifecycle_service_pb2_grpc,
)


@dataclass(frozen=True)
class ExportFanSessionIdRecord:
    """What export_fan_session_id keeps of each LookupFanSession response."""

    correlation_id: str
    status: str


class ExportFanSessionIdWriter(Protocol):
    """Where export_fan_session_id hands each record."""

    async def push(self, record: ExportFanSessionIdRecord) -> None: ...


class ExportFanSessionIdFeatureFlagValidation:
    """Sends records to acme.featureflags.v1.FeatureFlagValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_validation_service_pb2_grpc.FeatureFlagValidationServiceStub(channel)

    async def push(self, record: ExportFanSessionIdRecord) -> None:
        await self.stub.ScoreFeatureFlag(
            featureflags_v1_feature_flag_validation_service_pb2.ScoreFeatureFlagRequest(
                feature_flag=featureflags_v1_featureflags_pb2.FeatureFlag(description=record.correlation_id),
            ),
            timeout=30,
        )


class ExportFanSessionIdLineageNodeLifecycle:
    """Sends records to acme.lineage.v1.LineageNodeLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_lifecycle_service_pb2_grpc.LineageNodeLifecycleServiceStub(channel)

    async def push(self, record: ExportFanSessionIdRecord) -> None:
        await self.stub.GetLineageNodeLifecycle(
            lineage_v1_lineage_node_lifecycle_service_pb2.GetLineageNodeLifecycleRequest(
                lineage_node_id=record.status,
            ),
            timeout=30,
        )


class ExportFanSessionIdDriverQuery:
    """Writes records to acme.drivers.v1.DriverQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = drivers_v1_driver_query_service_pb2_grpc.DriverQueryServiceStub(channel)

    async def push(self, record: ExportFanSessionIdRecord) -> None:
        await self.stub.CountDrivers(
            drivers_v1_driver_query_service_pb2.CountDriversRequest(
                filter=drivers_v1_driver_query_service_pb2.CountDriversRequest.Filter(
                    owner_id=record.correlation_id,
                    region=record.status,
                ),
            ),
            timeout=30,
        )


async def export_fan_session_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.fanportal.v1.FanSessionQueryService/LookupFanSession and hands what it keeps to the sink of its
    kind.
    """
    reader = fanportal_v1_fan_session_query_service_pb2_grpc.FanSessionQueryServiceStub(channel)
    got = await reader.LookupFanSession(
        fanportal_v1_fan_session_query_service_pb2.LookupFanSessionRequest(fan_session_id="live-export-fan-session-id"),
        timeout=30,
    )
    item = ExportFanSessionIdRecord(
        correlation_id=got.result.correlation_id,
        status=got.result.status,
    )
    sinks: list[ExportFanSessionIdWriter] = [
        ExportFanSessionIdFeatureFlagValidation(channel),
        ExportFanSessionIdLineageNodeLifecycle(channel),
        ExportFanSessionIdDriverQuery(channel),
    ]
    await sinks[2].push(item)
