"""Mirror get feature views id: reads acme.featurestore.v1.FeatureViewService/BatchGetFeatureViews and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_lifecycle_service_pb2 as analytics_v1_cohort_lifecycle_service_pb2
from acme.analytics.v1 import cohort_lifecycle_service_pb2_grpc as analytics_v1_cohort_lifecycle_service_pb2_grpc
from acme.featurestore.v1 import feature_view_service_pb2 as featurestore_v1_feature_view_service_pb2
from acme.featurestore.v1 import feature_view_service_pb2_grpc as featurestore_v1_feature_view_service_pb2_grpc
from acme.modelregistry.v1 import deployment_sync_service_pb2 as modelregistry_v1_deployment_sync_service_pb2
from acme.modelregistry.v1 import deployment_sync_service_pb2_grpc as modelregistry_v1_deployment_sync_service_pb2_grpc
from acme.yards.v1 import yard_calculation_service_pb2 as yards_v1_yard_calculation_service_pb2
from acme.yards.v1 import yard_calculation_service_pb2_grpc as yards_v1_yard_calculation_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorGetFeatureViewsIdRecord:
    """What mirror_get_feature_views_id keeps of each BatchGetFeatureViews response."""

    correlation_id: str
    message: str


class MirrorGetFeatureViewsIdWriter(Protocol):
    """Where mirror_get_feature_views_id hands each record."""

    async def send(self, record: MirrorGetFeatureViewsIdRecord) -> None: ...


class MirrorGetFeatureViewsIdCohortLifecycle:
    """Hands records to acme.analytics.v1.CohortLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_lifecycle_service_pb2_grpc.CohortLifecycleServiceStub(channel)

    @retry_transient
    async def send(self, record: MirrorGetFeatureViewsIdRecord) -> None:
        await self.stub.ExpireCohort(
            analytics_v1_cohort_lifecycle_service_pb2.ExpireCohortRequest(
                cohort_id=record.correlation_id,
                details=analytics_v1_cohort_lifecycle_service_pb2.ExpireCohortRequest.Details(
                    reason_code=record.message,
                ),
            ),
            timeout=30,
        )


class MirrorGetFeatureViewsIdYardCalculation:
    """Sends records to acme.yards.v1.YardCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = yards_v1_yard_calculation_service_pb2_grpc.YardCalculationServiceStub(channel)

    async def send(self, record: MirrorGetFeatureViewsIdRecord) -> None:
        await self.stub.EstimateYard(
            yards_v1_yard_calculation_service_pb2.EstimateYardRequest(
                details=yards_v1_yard_calculation_service_pb2.EstimateYardRequest.Details(currency_code=record.message),
                reason=record.correlation_id,
            ),
            timeout=30,
        )


class MirrorGetFeatureViewsIdDeploymentSync:
    """Sends records to acme.modelregistry.v1.DeploymentSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_sync_service_pb2_grpc.DeploymentSyncServiceStub(channel)

    async def send(self, record: MirrorGetFeatureViewsIdRecord) -> None:
        await self.stub.GetDeploymentSyncState(
            modelregistry_v1_deployment_sync_service_pb2.GetDeploymentSyncStateRequest(
                deployment_id=record.message,
            ),
            timeout=30,
        )


class MirrorGetFeatureViewsIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: MirrorGetFeatureViewsIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def mirror_get_feature_views_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewService/BatchGetFeatureViews and hands what it keeps to the sink of its
    kind.
    """
    upstream = featurestore_v1_feature_view_service_pb2_grpc.FeatureViewServiceStub(channel)
    reply = await upstream.BatchGetFeatureViews(
        featurestore_v1_feature_view_service_pb2.BatchGetFeatureViewsRequest(),
        timeout=30,
    )
    row = MirrorGetFeatureViewsIdRecord(
        correlation_id=reply.result.correlation_id,
        message=reply.result.message,
    )
    await deliver_mirror_get_feature_views_id(channel, "deployment-sync", row)


async def deliver_mirror_get_feature_views_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorGetFeatureViewsIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: MirrorGetFeatureViewsIdWriter
    match kind:
        case "cohort-lifecycle":
            sink = MirrorGetFeatureViewsIdCohortLifecycle(channel)
        case "yard-calculation":
            sink = MirrorGetFeatureViewsIdYardCalculation(channel)
        case "deployment-sync":
            sink = MirrorGetFeatureViewsIdDeploymentSync(channel)
        case _:
            sink = MirrorGetFeatureViewsIdLogOnly()
    await sink.send(record)
