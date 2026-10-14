"""Backfill anomaly feedback workflows id: reads
acme.anomalies.v1.AnomalyFeedbackWorkflowService/ListAnomalyFeedbackWorkflows and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2 as anomalies_v1_anomaly_feedback_workflow_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_workflow_service_pb2_grpc as anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc,
)
from acme.audit.v1 import audit_event_query_service_pb2 as audit_v1_audit_event_query_service_pb2
from acme.audit.v1 import audit_event_query_service_pb2_grpc as audit_v1_audit_event_query_service_pb2_grpc
from acme.fanportal.v1 import fan_session_service_pb2 as fanportal_v1_fan_session_service_pb2
from acme.fanportal.v1 import fan_session_service_pb2_grpc as fanportal_v1_fan_session_service_pb2_grpc
from acme.labeling.v1 import label_set_sync_service_pb2 as labeling_v1_label_set_sync_service_pb2
from acme.labeling.v1 import label_set_sync_service_pb2_grpc as labeling_v1_label_set_sync_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillAnomalyFeedbackWorkflowsIdRecord:
    """What backfill_anomaly_feedback_workflows_id keeps of each ListAnomalyFeedbackWorkflows response."""

    correlation_id: str
    message: str


class BackfillAnomalyFeedbackWorkflowsIdSink(Protocol):
    """Where backfill_anomaly_feedback_workflows_id hands each record."""

    async def write(self, record: BackfillAnomalyFeedbackWorkflowsIdRecord) -> None: ...


class BackfillAnomalyFeedbackWorkflowsIdFanSession:
    """Sends records to acme.fanportal.v1.FanSessionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fanportal_v1_fan_session_service_pb2_grpc.FanSessionServiceStub(channel)

    async def write(self, record: BackfillAnomalyFeedbackWorkflowsIdRecord) -> None:
        await self.stub.ListFanSessions(
            fanportal_v1_fan_session_service_pb2.ListFanSessionsRequest(
                filter=fanportal_v1_fan_session_service_pb2.ListFanSessionsRequest.Filter(query=record.correlation_id),
            ),
            timeout=30,
        )


class BackfillAnomalyFeedbackWorkflowsIdAuditEventQuery:
    """Hands records to acme.audit.v1.AuditEventQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = audit_v1_audit_event_query_service_pb2_grpc.AuditEventQueryServiceStub(channel)

    async def write(self, record: BackfillAnomalyFeedbackWorkflowsIdRecord) -> None:
        await self.stub.LookupAuditEvent(
            audit_v1_audit_event_query_service_pb2.LookupAuditEventRequest(
                audit_event_id=record.correlation_id,
            ),
            timeout=30,
        )


class BackfillAnomalyFeedbackWorkflowsIdLabelSetSync:
    """Writes records to acme.labeling.v1.LabelSetSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_sync_service_pb2_grpc.LabelSetSyncServiceStub(channel)

    @retry_transient
    async def write(self, record: BackfillAnomalyFeedbackWorkflowsIdRecord) -> None:
        await self.stub.ResolveLabelSetConflict(
            labeling_v1_label_set_sync_service_pb2.ResolveLabelSetConflictRequest(
                details=labeling_v1_label_set_sync_service_pb2.ResolveLabelSetConflictRequest.Details(
                    checksum=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class BackfillAnomalyFeedbackWorkflowsIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: BackfillAnomalyFeedbackWorkflowsIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def backfill_anomaly_feedback_workflows_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.AnomalyFeedbackWorkflowService/ListAnomalyFeedbackWorkflows and hands what it keeps
    to the sink of its kind.
    """
    reader = anomalies_v1_anomaly_feedback_workflow_service_pb2_grpc.AnomalyFeedbackWorkflowServiceStub(channel)
    response = await reader.ListAnomalyFeedbackWorkflows(
        anomalies_v1_anomaly_feedback_workflow_service_pb2.ListAnomalyFeedbackWorkflowsRequest(order_by="live-backfill-anomaly-feedback-workflows-id"),
        timeout=30,
    )
    record = BackfillAnomalyFeedbackWorkflowsIdRecord(
        correlation_id=response.result.correlation_id,
        message=response.result.message,
    )
    await dispatch_backfill_anomaly_feedback_workflows_id(channel, "fan-session", record)


async def dispatch_backfill_anomaly_feedback_workflows_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillAnomalyFeedbackWorkflowsIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = BackfillAnomalyFeedbackWorkflowsIdLogOnly().write
    if kind == "fan-session":
        write = BackfillAnomalyFeedbackWorkflowsIdFanSession(channel).write
    elif kind == "audit-event-query":
        write = BackfillAnomalyFeedbackWorkflowsIdAuditEventQuery(channel).write
    elif kind == "label-set-sync":
        write = BackfillAnomalyFeedbackWorkflowsIdLabelSetSync(channel).write
    await write(record)
