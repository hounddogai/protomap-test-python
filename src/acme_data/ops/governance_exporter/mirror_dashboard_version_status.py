"""Mirror dashboard version status: reads acme.metrics.v1.DashboardHistoryService/RecordDashboardVersion and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.anomalies.v1 import anomaly_query_service_pb2 as anomalies_v1_anomaly_query_service_pb2
from acme.anomalies.v1 import anomaly_query_service_pb2_grpc as anomalies_v1_anomaly_query_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_view_calculation_service_pb2 as featurestore_v1_feature_view_calculation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_calculation_service_pb2_grpc as featurestore_v1_feature_view_calculation_service_pb2_grpc,
)
from acme.metrics.v1 import dashboard_history_service_pb2 as metrics_v1_dashboard_history_service_pb2
from acme.metrics.v1 import dashboard_history_service_pb2_grpc as metrics_v1_dashboard_history_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorDashboardVersionStatusRecord:
    """What mirror_dashboard_version_status keeps of each RecordDashboardVersion response."""

    status: str
    dashboard_id: str
    notes: str
    message: str


class MirrorDashboardVersionStatusSink(Protocol):
    """Where mirror_dashboard_version_status hands each record."""

    async def apply(self, record: MirrorDashboardVersionStatusRecord) -> None: ...


class MirrorDashboardVersionStatusAdmissionQuery:
    """Passes records to acme.admissions.v1.AdmissionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)

    async def apply(self, record: MirrorDashboardVersionStatusRecord) -> None:
        await self.stub.LookupAdmission(
            admissions_v1_admission_query_service_pb2.LookupAdmissionRequest(
                admission_id=record.message,
            ),
            timeout=30,
        )


class MirrorDashboardVersionStatusAnomalyQuery:
    """Writes records to acme.anomalies.v1.AnomalyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_query_service_pb2_grpc.AnomalyQueryServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorDashboardVersionStatusRecord) -> None:
        await self.stub.PeekAnomaly(
            anomalies_v1_anomaly_query_service_pb2.PeekAnomalyRequest(
                anomaly_id=record.status,
            ),
            timeout=30,
        )


class MirrorDashboardVersionStatusFeatureViewCalculation:
    """Passes records to acme.featurestore.v1.FeatureViewCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_calculation_service_pb2_grpc.FeatureViewCalculationServiceStub(channel)

    async def apply(self, record: MirrorDashboardVersionStatusRecord) -> None:
        await self.stub.CompareFeatureViewOptions(
            featurestore_v1_feature_view_calculation_service_pb2.CompareFeatureViewOptionsRequest(
                feature_view_id=record.message,
            ),
            timeout=30,
        )


async def mirror_dashboard_version_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.DashboardHistoryService/RecordDashboardVersion and hands what it keeps to the sink of
    its kind.
    """
    reader = metrics_v1_dashboard_history_service_pb2_grpc.DashboardHistoryServiceStub(channel)
    reply = await reader.RecordDashboardVersion(
        metrics_v1_dashboard_history_service_pb2.RecordDashboardVersionRequest(dashboard_id="live-mirror-dashboard-version-status"),
        timeout=30,
    )
    entry = MirrorDashboardVersionStatusRecord(
        status=reply.result.status,
        dashboard_id=reply.dashboard.dashboard_id,
        notes=reply.dashboard.notes,
        message=reply.result.message,
    )
    sinks: list[MirrorDashboardVersionStatusSink] = [
        MirrorDashboardVersionStatusAdmissionQuery(channel),
        MirrorDashboardVersionStatusAnomalyQuery(channel),
        MirrorDashboardVersionStatusFeatureViewCalculation(channel),
    ]
    await sinks[0].apply(entry)
