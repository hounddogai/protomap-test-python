"""Backfill deliveries message: reads acme.deliveries.v1.DeliveryQueryService/SuggestDeliveries and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.audit.v1 import audit_event_validation_service_pb2 as audit_v1_audit_event_validation_service_pb2
from acme.audit.v1 import audit_event_validation_service_pb2_grpc as audit_v1_audit_event_validation_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.configuration.v1 import config_set_service_pb2 as configuration_v1_config_set_service_pb2
from acme.configuration.v1 import config_set_service_pb2_grpc as configuration_v1_config_set_service_pb2_grpc
from acme.deliveries.v1 import delivery_query_service_pb2 as deliveries_v1_delivery_query_service_pb2
from acme.deliveries.v1 import delivery_query_service_pb2_grpc as deliveries_v1_delivery_query_service_pb2_grpc
from acme.notifications.v1 import (
    notification_validation_service_pb2 as notifications_v1_notification_validation_service_pb2,
)
from acme.notifications.v1 import (
    notification_validation_service_pb2_grpc as notifications_v1_notification_validation_service_pb2_grpc,
)
from acme.notifications.v1 import notifications_pb2 as notifications_v1_notifications_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillDeliveriesMessageRecord:
    """What backfill_deliveries_message keeps of each SuggestDeliveries response."""

    message: str
    status: str
    correlation_id: str
    next_page_token: str


class BackfillDeliveriesMessageTarget(Protocol):
    """Where backfill_deliveries_message hands each record."""

    async def send(self, record: BackfillDeliveriesMessageRecord) -> None: ...


class BackfillDeliveriesMessageNotificationValidation:
    """Sends records to acme.notifications.v1.NotificationValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = notifications_v1_notification_validation_service_pb2_grpc.NotificationValidationServiceStub(channel)

    async def send(self, record: BackfillDeliveriesMessageRecord) -> None:
        await self.stub.LintNotifications(
            notifications_v1_notification_validation_service_pb2.LintNotificationsRequest(
                notification=notifications_v1_notifications_pb2.Notification(notification_id=record.correlation_id),
                details=notifications_v1_notification_validation_service_pb2.LintNotificationsRequest.Details(
                    locale=record.next_page_token,
                ),
                notification_id=record.message,
            ),
            timeout=15,
        )


class BackfillDeliveriesMessageConfigSet:
    """Hands records to acme.configuration.v1.ConfigSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_service_pb2_grpc.ConfigSetServiceStub(channel)

    async def send(self, record: BackfillDeliveriesMessageRecord) -> None:
        await self.stub.SearchConfigSets(
            configuration_v1_config_set_service_pb2.SearchConfigSetsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=15,
        )


class BackfillDeliveriesMessageAuditEventValidation:
    """Passes records to acme.audit.v1.AuditEventValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = audit_v1_audit_event_validation_service_pb2_grpc.AuditEventValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: BackfillDeliveriesMessageRecord) -> None:
        await self.stub.NormalizeAuditEvent(
            audit_v1_audit_event_validation_service_pb2.NormalizeAuditEventRequest(
                reason=record.next_page_token,
            ),
            timeout=15,
        )


class BackfillDeliveriesMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: BackfillDeliveriesMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def backfill_deliveries_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.deliveries.v1.DeliveryQueryService/SuggestDeliveries and hands what it keeps to the sink of its
    kind.
    """
    reader = deliveries_v1_delivery_query_service_pb2_grpc.DeliveryQueryServiceStub(channel)
    reply = await reader.SuggestDeliveries(
        deliveries_v1_delivery_query_service_pb2.SuggestDeliveriesRequest(order_by="default-backfill-deliveries-message"),
        timeout=15,
    )
    entry = BackfillDeliveriesMessageRecord(
        message=reply.result.message,
        status=normalize(reply.result.status),
        correlation_id=reply.result.correlation_id,
        next_page_token=reply.page_info.next_page_token,
    )
    await deliver_backfill_deliveries_message(channel, "notification-validation", entry)


async def deliver_backfill_deliveries_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillDeliveriesMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: BackfillDeliveriesMessageTarget = BackfillDeliveriesMessageLogOnly()
    if kind == "notification-validation":
        sink = BackfillDeliveriesMessageNotificationValidation(channel)
    elif kind == "config-set":
        sink = BackfillDeliveriesMessageConfigSet(channel)
    elif kind == "audit-event-validation":
        sink = BackfillDeliveriesMessageAuditEventValidation(channel)
    await sink.send(record)
