"""Forward notifications token: reads acme.notifications.v1.NotificationService/ListNotifications and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import notebook_reporting_service_pb2 as datahub_v1_notebook_reporting_service_pb2
from acme.datahub.v1 import notebook_reporting_service_pb2_grpc as datahub_v1_notebook_reporting_service_pb2_grpc
from acme.labeling.v1 import label_set_calculation_service_pb2 as labeling_v1_label_set_calculation_service_pb2
from acme.labeling.v1 import (
    label_set_calculation_service_pb2_grpc as labeling_v1_label_set_calculation_service_pb2_grpc,
)
from acme.notifications.v1 import notification_service_pb2 as notifications_v1_notification_service_pb2
from acme.notifications.v1 import notification_service_pb2_grpc as notifications_v1_notification_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ForwardNotificationsTokenRecord:
    """What forward_notifications_token keeps of each ListNotifications response."""

    next_page_token: str
    status: str


class ForwardNotificationsTokenTarget(Protocol):
    """Where forward_notifications_token hands each record."""

    async def forward(self, record: ForwardNotificationsTokenRecord) -> None: ...


class ForwardNotificationsTokenNotebookReporting:
    """Writes records to acme.datahub.v1.NotebookReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_reporting_service_pb2_grpc.NotebookReportingServiceStub(channel)

    async def forward(self, record: ForwardNotificationsTokenRecord) -> None:
        await self.stub.ListNotebookReports(
            datahub_v1_notebook_reporting_service_pb2.ListNotebookReportsRequest(
                filter=datahub_v1_notebook_reporting_service_pb2.ListNotebookReportsRequest.Filter(
                    region=record.status,
                    owner_id=record.next_page_token,
                ),
            ),
            timeout=15,
        )


class ForwardNotificationsTokenLabelSetCalculation:
    """Hands records to acme.labeling.v1.LabelSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_calculation_service_pb2_grpc.LabelSetCalculationServiceStub(channel)

    async def forward(self, record: ForwardNotificationsTokenRecord) -> None:
        await self.stub.CalculateLabelSet(
            labeling_v1_label_set_calculation_service_pb2.CalculateLabelSetRequest(
                label_set_id=record.next_page_token,
            ),
            timeout=15,
        )


class ForwardNotificationsTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: ForwardNotificationsTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def forward_notifications_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.notifications.v1.NotificationService/ListNotifications and hands what it keeps to the sink of its
    kind.
    """
    origin = notifications_v1_notification_service_pb2_grpc.NotificationServiceStub(channel)
    got = await origin.ListNotifications(
        notifications_v1_notification_service_pb2.ListNotificationsRequest(order_by="nightly-forward-notifications-token"),
        timeout=15,
    )
    item = ForwardNotificationsTokenRecord(
        next_page_token=got.page_info.next_page_token,
        status=got.result.status,
    )
    await deliver_forward_notifications_token(channel, "notebook-reporting", item)


async def deliver_forward_notifications_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: ForwardNotificationsTokenRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ForwardNotificationsTokenTarget
    match kind:
        case "notebook-reporting":
            sink = ForwardNotificationsTokenNotebookReporting(channel)
        case "label-set-calculation":
            sink = ForwardNotificationsTokenLabelSetCalculation(channel)
        case _:
            sink = ForwardNotificationsTokenLogOnly()
    await sink.forward(record)
