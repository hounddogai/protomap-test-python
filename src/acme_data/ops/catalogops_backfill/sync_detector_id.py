"""Sync detector id: reads acme.anomalies.v1.DetectorValidationService/ScoreDetector and hands what it keeps to
acme.pipelines.v1.PipelineStepSyncService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.anomalies.v1 import detector_validation_service_pb2 as anomalies_v1_detector_validation_service_pb2
from acme.anomalies.v1 import detector_validation_service_pb2_grpc as anomalies_v1_detector_validation_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_sync_service_pb2 as pipelines_v1_pipeline_step_sync_service_pb2
from acme.pipelines.v1 import pipeline_step_sync_service_pb2_grpc as pipelines_v1_pipeline_step_sync_service_pb2_grpc
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class SyncDetectorIdRecord:
    """What sync_detector_id keeps of each ScoreDetector response."""

    detector_id: str
    description: str
    currency_code: str
    name: str


class SyncDetectorIdPipelineStepSync:
    """Hands records to acme.pipelines.v1.PipelineStepSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_sync_service_pb2_grpc.PipelineStepSyncServiceStub(channel)

    async def send(self, record: SyncDetectorIdRecord) -> None:
        await self.stub.ReconcilePipelineSteps(
            pipelines_v1_pipeline_step_sync_service_pb2.ReconcilePipelineStepsRequest(
                pipeline_step=pipelines_v1_pipelines_pb2.PipelineStep(description=record.detector_id),
                details=pipelines_v1_pipeline_step_sync_service_pb2.ReconcilePipelineStepsRequest.Details(
                    cursor=record.description,
                    resolution=record.name,
                ),
            ),
            timeout=15,
        )


async def sync_detector_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.DetectorValidationService/ScoreDetector and hands what it keeps to
    acme.pipelines.v1.PipelineStepSyncService.
    """
    origin = anomalies_v1_detector_validation_service_pb2_grpc.DetectorValidationServiceStub(channel)
    response = await origin.ScoreDetector(
        anomalies_v1_detector_validation_service_pb2.ScoreDetectorRequest(detector_id="primary-sync-detector-id"),
        timeout=15,
    )
    entry = SyncDetectorIdRecord(
        detector_id=response.detector.detector_id,
        description=response.detector.description,
        currency_code=normalize(response.breakdown.currency_code),
        name=normalize(response.detector.name),
    )
    await SyncDetectorIdPipelineStepSync(channel).send(entry)
