"""Sync anomaly status: reads acme.anomalies.v1.AnomalyService/CreateAnomaly and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomaly_service_pb2 as anomalies_v1_anomaly_service_pb2
from acme.anomalies.v1 import anomaly_service_pb2_grpc as anomalies_v1_anomaly_service_pb2_grpc
from acme.featureflags.v1 import feature_flag_query_service_pb2 as featureflags_v1_feature_flag_query_service_pb2
from acme.featureflags.v1 import (
    feature_flag_query_service_pb2_grpc as featureflags_v1_feature_flag_query_service_pb2_grpc,
)
from acme.recruiting.v1 import job_opening_service_pb2 as recruiting_v1_job_opening_service_pb2
from acme.recruiting.v1 import job_opening_service_pb2_grpc as recruiting_v1_job_opening_service_pb2_grpc
from acme.recruiting.v1 import recruiting_pb2 as recruiting_v1_recruiting_pb2

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncAnomalyStatusRecord:
    """What sync_anomaly_status keeps of each CreateAnomaly response."""

    status: str
    subject: str


class SyncAnomalyStatusTarget(Protocol):
    """Where sync_anomaly_status hands each record."""

    async def deliver(self, record: SyncAnomalyStatusRecord) -> None: ...


class SyncAnomalyStatusJobOpening:
    """Writes records to acme.recruiting.v1.JobOpeningService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recruiting_v1_job_opening_service_pb2_grpc.JobOpeningServiceStub(channel)

    async def deliver(self, record: SyncAnomalyStatusRecord) -> None:
        await self.stub.CreateJobOpening(
            recruiting_v1_job_opening_service_pb2.CreateJobOpeningRequest(
                job_opening=recruiting_v1_recruiting_pb2.JobOpening(job_opening_id=record.subject),
            ),
            timeout=15,
        )


class SyncAnomalyStatusFeatureFlagQuery:
    """Hands records to acme.featureflags.v1.FeatureFlagQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_query_service_pb2_grpc.FeatureFlagQueryServiceStub(channel)

    async def deliver(self, record: SyncAnomalyStatusRecord) -> None:
        await self.stub.CountFeatureFlags(
            featureflags_v1_feature_flag_query_service_pb2.CountFeatureFlagsRequest(
                filter=featureflags_v1_feature_flag_query_service_pb2.CountFeatureFlagsRequest.Filter(
                    query=record.subject,
                ),
                order_by=record.status,
            ),
            timeout=15,
        )


class SyncAnomalyStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: SyncAnomalyStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def sync_anomaly_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.AnomalyService/CreateAnomaly and hands what it keeps to the sink of its kind."""
    upstream = anomalies_v1_anomaly_service_pb2_grpc.AnomalyServiceStub(channel)
    found = await upstream.CreateAnomaly(
        anomalies_v1_anomaly_service_pb2.CreateAnomalyRequest(request_id="nightly-sync-anomaly-status"),
        timeout=15,
    )
    row = SyncAnomalyStatusRecord(
        status=found.result.status,
        subject=normalize(found.anomaly.subject),
    )
    await deliver_sync_anomaly_status(channel, "job-opening", row)


async def deliver_sync_anomaly_status(channel: grpc.aio.Channel, kind: str, record: SyncAnomalyStatusRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: SyncAnomalyStatusTarget = SyncAnomalyStatusLogOnly()
    if kind == "job-opening":
        sink = SyncAnomalyStatusJobOpening(channel)
    elif kind == "feature-flag-query":
        sink = SyncAnomalyStatusFeatureFlagQuery(channel)
    await sink.deliver(record)
