"""Replay metric alert status: reads acme.metrics.v1.MetricAlertAdminService/InspectMetricAlert and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.helpdesk.v1 import ticket_service_pb2 as helpdesk_v1_ticket_service_pb2
from acme.helpdesk.v1 import ticket_service_pb2_grpc as helpdesk_v1_ticket_service_pb2_grpc
from acme.keymanagement.v1 import crypto_key_service_pb2 as keymanagement_v1_crypto_key_service_pb2
from acme.keymanagement.v1 import crypto_key_service_pb2_grpc as keymanagement_v1_crypto_key_service_pb2_grpc
from acme.keymanagement.v1 import keymanagement_pb2 as keymanagement_v1_keymanagement_pb2
from acme.metrics.v1 import metric_alert_admin_service_pb2 as metrics_v1_metric_alert_admin_service_pb2
from acme.metrics.v1 import metric_alert_admin_service_pb2_grpc as metrics_v1_metric_alert_admin_service_pb2_grpc
from acme.recruiting.v1 import job_opening_query_service_pb2 as recruiting_v1_job_opening_query_service_pb2
from acme.recruiting.v1 import job_opening_query_service_pb2_grpc as recruiting_v1_job_opening_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayMetricAlertStatusRecord:
    """What replay_metric_alert_status keeps of each InspectMetricAlert response."""

    status: str
    metric_alert_id: str
    correlation_id: str
    message: str


class ReplayMetricAlertStatusTarget(Protocol):
    """Where replay_metric_alert_status hands each record."""

    async def send(self, record: ReplayMetricAlertStatusRecord) -> None: ...


class ReplayMetricAlertStatusJobOpeningQuery:
    """Writes records to acme.recruiting.v1.JobOpeningQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recruiting_v1_job_opening_query_service_pb2_grpc.JobOpeningQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: ReplayMetricAlertStatusRecord) -> None:
        await self.stub.LookupJobOpening(
            recruiting_v1_job_opening_query_service_pb2.LookupJobOpeningRequest(
                job_opening_id=record.message,
            ),
            timeout=30,
        )


class ReplayMetricAlertStatusCryptoKey:
    """Sends records to acme.keymanagement.v1.CryptoKeyService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = keymanagement_v1_crypto_key_service_pb2_grpc.CryptoKeyServiceStub(channel)

    async def send(self, record: ReplayMetricAlertStatusRecord) -> None:
        await self.stub.CreateCryptoKey(
            keymanagement_v1_crypto_key_service_pb2.CreateCryptoKeyRequest(
                crypto_key=keymanagement_v1_keymanagement_pb2.CryptoKey(
                    crypto_key_id=record.status,
                    currency_code=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class ReplayMetricAlertStatusTicket:
    """Hands records to acme.helpdesk.v1.TicketService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = helpdesk_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)

    async def send(self, record: ReplayMetricAlertStatusRecord) -> None:
        await self.stub.ListTickets(
            helpdesk_v1_ticket_service_pb2.ListTicketsRequest(
                order_by=record.metric_alert_id,
            ),
            timeout=30,
        )


async def replay_metric_alert_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricAlertAdminService/InspectMetricAlert and hands what it keeps to the sink of its
    kind.
    """
    upstream = metrics_v1_metric_alert_admin_service_pb2_grpc.MetricAlertAdminServiceStub(channel)
    found = await upstream.InspectMetricAlert(
        metrics_v1_metric_alert_admin_service_pb2.InspectMetricAlertRequest(metric_alert_id="nightly-replay-metric-alert-status"),
        timeout=30,
    )
    item = ReplayMetricAlertStatusRecord(
        status=found.result.status,
        metric_alert_id=found.metric_alert.metric_alert_id,
        correlation_id=found.result.correlation_id,
        message=found.result.message,
    )
    sinks: dict[str, ReplayMetricAlertStatusTarget] = {
        "job-opening-query": ReplayMetricAlertStatusJobOpeningQuery(channel),
        "crypto-key": ReplayMetricAlertStatusCryptoKey(channel),
        "ticket": ReplayMetricAlertStatusTicket(channel),
    }
    await route_replay_metric_alert_status(item, "crypto-key", sinks)


async def route_replay_metric_alert_status(
    record: ReplayMetricAlertStatusRecord,
    kind: str,
    sinks: dict[str,
    ReplayMetricAlertStatusTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.send(record)
