"""Forward detector id: reads acme.anomalies.v1.DetectorApprovalService/RejectDetector and hands what it keeps to
acme.metrics.v1.DashboardHistoryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.anomalies.v1 import detector_approval_service_pb2 as anomalies_v1_detector_approval_service_pb2
from acme.anomalies.v1 import detector_approval_service_pb2_grpc as anomalies_v1_detector_approval_service_pb2_grpc
from acme.metrics.v1 import dashboard_history_service_pb2 as metrics_v1_dashboard_history_service_pb2
from acme.metrics.v1 import dashboard_history_service_pb2_grpc as metrics_v1_dashboard_history_service_pb2_grpc
from acme.metrics.v1 import metrics_pb2 as metrics_v1_metrics_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ForwardDetectorIdRecord:
    """What forward_detector_id keeps of each RejectDetector response."""

    reference_id: str
    name: str
    detector_id: str
    correlation_id: str


class ForwardDetectorIdDashboardHistory:
    """Writes records to acme.metrics.v1.DashboardHistoryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_dashboard_history_service_pb2_grpc.DashboardHistoryServiceStub(channel)

    async def forward(self, record: ForwardDetectorIdRecord) -> None:
        await self.stub.RevertDashboard(
            metrics_v1_dashboard_history_service_pb2.RevertDashboardRequest(
                dashboard=metrics_v1_metrics_pb2.Dashboard(notes=record.correlation_id),
                details=metrics_v1_dashboard_history_service_pb2.RevertDashboardRequest.Details(
                    author_email=record.detector_id,
                ),
            ),
            timeout=5,
        )


async def forward_detector_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.DetectorApprovalService/RejectDetector and hands what it keeps to
    acme.metrics.v1.DashboardHistoryService.
    """
    origin = anomalies_v1_detector_approval_service_pb2_grpc.DetectorApprovalServiceStub(channel)
    got = await origin.RejectDetector(
        anomalies_v1_detector_approval_service_pb2.RejectDetectorRequest(detector_id="main-forward-detector-id"),
        timeout=5,
    )
    row = ForwardDetectorIdRecord(
        reference_id=got.outcome.reference_id,
        name=got.detector.name,
        detector_id=normalize(got.detector.detector_id),
        correlation_id=got.result.correlation_id,
    )
    await ForwardDetectorIdDashboardHistory(channel).forward(row)
