"""Mirror detector workflow status: reads acme.anomalies.v1.DetectorWorkflowService/StartDetectorWorkflow and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import detector_approval_service_pb2 as anomalies_v1_detector_approval_service_pb2
from acme.anomalies.v1 import detector_approval_service_pb2_grpc as anomalies_v1_detector_approval_service_pb2_grpc
from acme.anomalies.v1 import detector_workflow_service_pb2 as anomalies_v1_detector_workflow_service_pb2
from acme.anomalies.v1 import detector_workflow_service_pb2_grpc as anomalies_v1_detector_workflow_service_pb2_grpc
from acme.audit.v1 import audit_event_service_pb2 as audit_v1_audit_event_service_pb2
from acme.audit.v1 import audit_event_service_pb2_grpc as audit_v1_audit_event_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorDetectorWorkflowStatusRecord:
    """What mirror_detector_workflow_status keeps of each StartDetectorWorkflow response."""

    status: str
    result_status: str
    detector_id: str


class MirrorDetectorWorkflowStatusSink(Protocol):
    """Where mirror_detector_workflow_status hands each record."""

    async def send(self, record: MirrorDetectorWorkflowStatusRecord) -> None: ...


class MirrorDetectorWorkflowStatusDetectorApproval:
    """Writes records to acme.anomalies.v1.DetectorApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_approval_service_pb2_grpc.DetectorApprovalServiceStub(channel)

    async def send(self, record: MirrorDetectorWorkflowStatusRecord) -> None:
        await self.stub.EscalateDetector(
            anomalies_v1_detector_approval_service_pb2.EscalateDetectorRequest(
                details=anomalies_v1_detector_approval_service_pb2.EscalateDetectorRequest.Details(
                    comment=record.status,
                ),
                detector_id=record.result_status,
            ),
            timeout=30,
        )


class MirrorDetectorWorkflowStatusAuditEvent:
    """Writes records to acme.audit.v1.AuditEventService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = audit_v1_audit_event_service_pb2_grpc.AuditEventServiceStub(channel)

    @retry_transient
    async def send(self, record: MirrorDetectorWorkflowStatusRecord) -> None:
        await self.stub.SearchAuditEvents(
            audit_v1_audit_event_service_pb2.SearchAuditEventsRequest(
                order_by=record.result_status,
                filter=audit_v1_audit_event_service_pb2.SearchAuditEventsRequest.Filter(query=record.status),
            ),
            timeout=30,
        )


async def mirror_detector_workflow_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.DetectorWorkflowService/StartDetectorWorkflow and hands what it keeps to the sink of
    its kind.
    """
    origin = anomalies_v1_detector_workflow_service_pb2_grpc.DetectorWorkflowServiceStub(channel)
    reply = await origin.StartDetectorWorkflow(
        anomalies_v1_detector_workflow_service_pb2.StartDetectorWorkflowRequest(reason="main-mirror-detector-workflow-status"),
        timeout=30,
    )
    item = MirrorDetectorWorkflowStatusRecord(
        status=normalize(reply.outcome.status),
        result_status=reply.result.status,
        detector_id=reply.detector.detector_id,
    )
    sinks: dict[str, MirrorDetectorWorkflowStatusSink] = {
        "detector-approval": MirrorDetectorWorkflowStatusDetectorApproval(channel),
        "audit-event": MirrorDetectorWorkflowStatusAuditEvent(channel),
    }
    for kind, sink in sinks.items():
        if kind != "detector-approval":
            continue
        await sink.send(item)
