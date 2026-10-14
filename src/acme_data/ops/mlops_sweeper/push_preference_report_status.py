"""Push preference report status: reads acme.customers.v1.PreferenceReportingService/SchedulePreferenceReport and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import preference_reporting_service_pb2 as customers_v1_preference_reporting_service_pb2
from acme.customers.v1 import (
    preference_reporting_service_pb2_grpc as customers_v1_preference_reporting_service_pb2_grpc,
)
from acme.notifications.v1 import notification_service_pb2 as notifications_v1_notification_service_pb2
from acme.notifications.v1 import notification_service_pb2_grpc as notifications_v1_notification_service_pb2_grpc
from acme.notifications.v1 import notifications_pb2 as notifications_v1_notifications_pb2
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2 as pipelines_v1_pipeline_lifecycle_service_pb2
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_lifecycle_service_pb2_grpc


@dataclass(frozen=True)
class PushPreferenceReportStatusRecord:
    """What push_preference_report_status keeps of each SchedulePreferenceReport response."""

    status: str
    message: str
    correlation_id: str
    timezone: str


class PushPreferenceReportStatusDestination(Protocol):
    """Where push_preference_report_status hands each record."""

    async def apply(self, record: PushPreferenceReportStatusRecord) -> None: ...


class PushPreferenceReportStatusNotification:
    """Hands records to acme.notifications.v1.NotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_service_pb2_grpc.NotificationServiceStub(channel)

    async def apply(self, record: PushPreferenceReportStatusRecord) -> None:
        await self.stub.CreateNotification(
            notifications_v1_notification_service_pb2.CreateNotificationRequest(
                notification=notifications_v1_notifications_pb2.Notification(subject=record.correlation_id),
            ),
            timeout=15,
        )


class PushPreferenceReportStatusPipelineLifecycle:
    """Writes records to acme.pipelines.v1.PipelineLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_lifecycle_service_pb2_grpc.PipelineLifecycleServiceStub(channel)

    async def apply(self, record: PushPreferenceReportStatusRecord) -> None:
        await self.stub.SuspendPipeline(
            pipelines_v1_pipeline_lifecycle_service_pb2.SuspendPipelineRequest(
                pipeline_id=record.correlation_id,
                details=pipelines_v1_pipeline_lifecycle_service_pb2.SuspendPipelineRequest.Details(
                    reason_code=record.status,
                ),
            ),
            timeout=15,
        )


async def push_preference_report_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.PreferenceReportingService/SchedulePreferenceReport and hands what it keeps to the
    sink of its kind.
    """
    origin = customers_v1_preference_reporting_service_pb2_grpc.PreferenceReportingServiceStub(channel)
    reply = await origin.SchedulePreferenceReport(
        customers_v1_preference_reporting_service_pb2.SchedulePreferenceReportRequest(preference_id="nightly-push-preference-report-status"),
        timeout=15,
    )
    item = PushPreferenceReportStatusRecord(
        status=reply.result.status,
        message=reply.result.message,
        correlation_id=reply.result.correlation_id,
        timezone=reply.period.timezone,
    )
    sinks: dict[str, PushPreferenceReportStatusDestination] = {
        "notification": PushPreferenceReportStatusNotification(channel),
        "pipeline-lifecycle": PushPreferenceReportStatusPipelineLifecycle(channel),
    }
    sink = sinks.get(os.environ.get("PUSH_PREFERENCE_REPORT_STATUS_TARGET", ""))
    if sink is None:
        return
    await sink.apply(item)
