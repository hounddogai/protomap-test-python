"""Push annotations message: reads acme.labeling.v1.AnnotationCalculationService/RecalculateAnnotations and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_workflow_service_pb2 as analytics_v1_cohort_workflow_service_pb2
from acme.analytics.v1 import cohort_workflow_service_pb2_grpc as analytics_v1_cohort_workflow_service_pb2_grpc
from acme.datahub.v1 import data_share_notification_service_pb2 as datahub_v1_data_share_notification_service_pb2
from acme.datahub.v1 import (
    data_share_notification_service_pb2_grpc as datahub_v1_data_share_notification_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_calculation_service_pb2 as labeling_v1_annotation_calculation_service_pb2
from acme.labeling.v1 import (
    annotation_calculation_service_pb2_grpc as labeling_v1_annotation_calculation_service_pb2_grpc,
)
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.pipelines.v1 import pipeline_run_validation_service_pb2 as pipelines_v1_pipeline_run_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_validation_service_pb2_grpc as pipelines_v1_pipeline_run_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PushAnnotationsMessageRecord:
    """What push_annotations_message keeps of each RecalculateAnnotations response."""

    message: str
    annotation_id: str


class PushAnnotationsMessageWriter(Protocol):
    """Where push_annotations_message hands each record."""

    async def send(self, record: PushAnnotationsMessageRecord) -> None: ...


class PushAnnotationsMessagePipelineRunValidation:
    """Sends records to acme.pipelines.v1.PipelineRunValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_validation_service_pb2_grpc.PipelineRunValidationServiceStub(channel)

    async def send(self, record: PushAnnotationsMessageRecord) -> None:
        await self.stub.NormalizePipelineRun(
            pipelines_v1_pipeline_run_validation_service_pb2.NormalizePipelineRunRequest(
                details=pipelines_v1_pipeline_run_validation_service_pb2.NormalizePipelineRunRequest.Details(
                    locale=record.message,
                ),
            ),
            timeout=15,
        )


class PushAnnotationsMessageCohortWorkflow:
    """Hands records to acme.analytics.v1.CohortWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_workflow_service_pb2_grpc.CohortWorkflowServiceStub(channel)

    async def send(self, record: PushAnnotationsMessageRecord) -> None:
        await self.stub.AdvanceCohortWorkflow(
            analytics_v1_cohort_workflow_service_pb2.AdvanceCohortWorkflowRequest(
                details=analytics_v1_cohort_workflow_service_pb2.AdvanceCohortWorkflowRequest.Details(
                    initiated_by=record.annotation_id,
                ),
            ),
            timeout=15,
        )


class PushAnnotationsMessageMediaAssetCalculation:
    """Writes records to acme.media.v1.MediaAssetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)

    async def send(self, record: PushAnnotationsMessageRecord) -> None:
        await self.stub.GetMediaAssetRates(
            media_v1_media_asset_calculation_service_pb2.GetMediaAssetRatesRequest(
                media_asset_id=record.message,
            ),
            timeout=15,
        )


class PushAnnotationsMessageDataShareNotification:
    """Passes records to acme.datahub.v1.DataShareNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_notification_service_pb2_grpc.DataShareNotificationServiceStub(channel)

    async def send(self, record: PushAnnotationsMessageRecord) -> None:
        await self.stub.SubscribeDataShareUpdates(
            datahub_v1_data_share_notification_service_pb2.SubscribeDataShareUpdatesRequest(
                details=datahub_v1_data_share_notification_service_pb2.SubscribeDataShareUpdatesRequest.Details(
                    template_id=record.message,
                    channel=record.annotation_id,
                ),
            ),
            timeout=15,
        )


async def push_annotations_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationCalculationService/RecalculateAnnotations and hands what it keeps to the
    sink of its kind.
    """
    origin = labeling_v1_annotation_calculation_service_pb2_grpc.AnnotationCalculationServiceStub(channel)
    response = await origin.RecalculateAnnotations(
        labeling_v1_annotation_calculation_service_pb2.RecalculateAnnotationsRequest(reason="default-push-annotations-message"),
        timeout=15,
    )
    item = PushAnnotationsMessageRecord(
        message=normalize(response.result.message),
        annotation_id=normalize(response.annotation.annotation_id),
    )
    for sink in (
        PushAnnotationsMessagePipelineRunValidation(channel),
        PushAnnotationsMessageCohortWorkflow(channel),
        PushAnnotationsMessageMediaAssetCalculation(channel),
        PushAnnotationsMessageDataShareNotification(channel),
    ):
        await sink.send(item)
