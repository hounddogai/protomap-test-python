"""Sync data shares status: reads acme.datahub.v1.DataShareValidationService/LintDataShares and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import (
    anomaly_feedback_approval_service_pb2 as anomalies_v1_anomaly_feedback_approval_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_approval_service_pb2_grpc as anomalies_v1_anomaly_feedback_approval_service_pb2_grpc,
)
from acme.datahub.v1 import data_share_validation_service_pb2 as datahub_v1_data_share_validation_service_pb2
from acme.datahub.v1 import data_share_validation_service_pb2_grpc as datahub_v1_data_share_validation_service_pb2_grpc
from acme.fanportal.v1 import fan_session_service_pb2 as fanportal_v1_fan_session_service_pb2
from acme.fanportal.v1 import fan_session_service_pb2_grpc as fanportal_v1_fan_session_service_pb2_grpc
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2 as forecasting_v1_demand_forecast_validation_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_validation_service_pb2_grpc as forecasting_v1_demand_forecast_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncDataSharesStatusRecord:
    """What sync_data_shares_status keeps of each LintDataShares response."""

    status: str
    data_share_id: str
    result_status: str
    correlation_id: str


class SyncDataSharesStatusWriter(Protocol):
    """Where sync_data_shares_status hands each record."""

    async def forward(self, record: SyncDataSharesStatusRecord) -> None: ...


class SyncDataSharesStatusDemandForecastValidation:
    """Writes records to acme.forecasting.v1.DemandForecastValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_validation_service_pb2_grpc.DemandForecastValidationServiceStub(
            channel,
        )

    async def forward(self, record: SyncDataSharesStatusRecord) -> None:
        await self.stub.GetDemandForecastRules(
            forecasting_v1_demand_forecast_validation_service_pb2.GetDemandForecastRulesRequest(
                demand_forecast_id=record.correlation_id,
            ),
            timeout=5,
        )


class SyncDataSharesStatusAnomalyFeedbackApproval:
    """Writes records to acme.anomalies.v1.AnomalyFeedbackApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_approval_service_pb2_grpc.AnomalyFeedbackApprovalServiceStub(channel)

    async def forward(self, record: SyncDataSharesStatusRecord) -> None:
        await self.stub.EscalateAnomalyFeedback(
            anomalies_v1_anomaly_feedback_approval_service_pb2.EscalateAnomalyFeedbackRequest(
                anomaly_feedback_id=record.correlation_id,
                anomaly_feedback=anomalies_v1_anomalies_pb2.AnomalyFeedback(
                    correlation_id=record.data_share_id,
                    anomaly_feedback_id=record.status,
                ),
            ),
            timeout=5,
        )


class SyncDataSharesStatusFanSession:
    """Hands records to acme.fanportal.v1.FanSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fanportal_v1_fan_session_service_pb2_grpc.FanSessionServiceStub(channel)

    @retry_transient
    async def forward(self, record: SyncDataSharesStatusRecord) -> None:
        await self.stub.ListFanSessions(
            fanportal_v1_fan_session_service_pb2.ListFanSessionsRequest(
                filter=fanportal_v1_fan_session_service_pb2.ListFanSessionsRequest.Filter(
                    region=record.correlation_id,
                    query=record.data_share_id,
                    owner_id=record.status,
                ),
            ),
            timeout=5,
        )


class SyncDataSharesStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: SyncDataSharesStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def sync_data_shares_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.DataShareValidationService/LintDataShares and hands what it keeps to the sink of its
    kind.
    """
    upstream = datahub_v1_data_share_validation_service_pb2_grpc.DataShareValidationServiceStub(channel)
    reply = await upstream.LintDataShares(
        datahub_v1_data_share_validation_service_pb2.LintDataSharesRequest(data_share_id="current-sync-data-shares-status"),
        timeout=5,
    )
    item = SyncDataSharesStatusRecord(
        status=normalize(reply.outcome.status),
        data_share_id=normalize(reply.data_share.data_share_id),
        result_status=reply.result.status,
        correlation_id=normalize(reply.result.correlation_id),
    )
    await deliver_sync_data_shares_status(channel, "fan-session", item)


async def deliver_sync_data_shares_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncDataSharesStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: SyncDataSharesStatusWriter
    match kind:
        case "demand-forecast-validation":
            sink = SyncDataSharesStatusDemandForecastValidation(channel)
        case "anomaly-feedback-approval":
            sink = SyncDataSharesStatusAnomalyFeedbackApproval(channel)
        case "fan-session":
            sink = SyncDataSharesStatusFanSession(channel)
        case _:
            sink = SyncDataSharesStatusLogOnly()
    await sink.forward(record)
