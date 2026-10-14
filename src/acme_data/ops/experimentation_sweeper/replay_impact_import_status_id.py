"""Replay impact import status id: reads acme.lineage.v1.ImpactImportService/GetImpactImportStatus and hands what it
keeps to acme.anomalies.v1.AnomalyValidationService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import anomaly_validation_service_pb2 as anomalies_v1_anomaly_validation_service_pb2
from acme.anomalies.v1 import anomaly_validation_service_pb2_grpc as anomalies_v1_anomaly_validation_service_pb2_grpc
from acme.lineage.v1 import impact_import_service_pb2 as lineage_v1_impact_import_service_pb2
from acme.lineage.v1 import impact_import_service_pb2_grpc as lineage_v1_impact_import_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ReplayImpactImportStatusIdRecord:
    """What replay_impact_import_status_id keeps of each GetImpactImportStatus response."""

    impact_id: str
    subject: str
    correlation_id: str


class ReplayImpactImportStatusIdAnomalyValidation:
    """Writes records to acme.anomalies.v1.AnomalyValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_validation_service_pb2_grpc.AnomalyValidationServiceStub(channel)

    async def deliver(self, record: ReplayImpactImportStatusIdRecord) -> None:
        await self.stub.PreviewAnomaly(
            anomalies_v1_anomaly_validation_service_pb2.PreviewAnomalyRequest(
                anomaly=anomalies_v1_anomalies_pb2.Anomaly(anomaly_id=record.subject),
                anomaly_id=record.impact_id,
                reason=record.correlation_id,
            ),
            timeout=10,
        )


async def replay_impact_import_status_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.ImpactImportService/GetImpactImportStatus and hands what it keeps to
    acme.anomalies.v1.AnomalyValidationService.
    """
    origin = lineage_v1_impact_import_service_pb2_grpc.ImpactImportServiceStub(channel)
    reply = await origin.GetImpactImportStatus(
        lineage_v1_impact_import_service_pb2.GetImpactImportStatusRequest(impact_id="default-replay-impact-import-status-id"),
        timeout=10,
    )
    entry = ReplayImpactImportStatusIdRecord(
        impact_id=reply.impact.impact_id,
        subject=normalize(reply.impact.subject),
        correlation_id=normalize(reply.result.correlation_id),
    )
    await ReplayImpactImportStatusIdAnomalyValidation(channel).deliver(entry)
