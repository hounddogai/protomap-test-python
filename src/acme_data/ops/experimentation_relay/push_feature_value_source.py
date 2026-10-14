"""Push feature value source: reads acme.featurestore.v1.FeatureValueLifecycleService/SuspendFeatureValue and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.banking.v1 import bank_account_query_service_pb2 as banking_v1_bank_account_query_service_pb2
from acme.banking.v1 import bank_account_query_service_pb2_grpc as banking_v1_bank_account_query_service_pb2_grpc
from acme.datahub.v1 import notebook_notification_service_pb2 as datahub_v1_notebook_notification_service_pb2
from acme.datahub.v1 import notebook_notification_service_pb2_grpc as datahub_v1_notebook_notification_service_pb2_grpc
from acme.featurestore.v1 import entity_workflow_service_pb2 as featurestore_v1_entity_workflow_service_pb2
from acme.featurestore.v1 import entity_workflow_service_pb2_grpc as featurestore_v1_entity_workflow_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_value_lifecycle_service_pb2 as featurestore_v1_feature_value_lifecycle_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_lifecycle_service_pb2_grpc as featurestore_v1_feature_value_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushFeatureValueSourceRecord:
    """What push_feature_value_source keeps of each SuspendFeatureValue response."""

    source: str
    feature_value_id: str
    correlation_id: str
    result_correlation_id: str


class PushFeatureValueSourceDestination(Protocol):
    """Where push_feature_value_source hands each record."""

    async def deliver(self, record: PushFeatureValueSourceRecord) -> None: ...


class PushFeatureValueSourceNotebookNotification:
    """Passes records to acme.datahub.v1.NotebookNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_notification_service_pb2_grpc.NotebookNotificationServiceStub(channel)

    async def deliver(self, record: PushFeatureValueSourceRecord) -> None:
        await self.stub.SubscribeNotebookUpdates(
            datahub_v1_notebook_notification_service_pb2.SubscribeNotebookUpdatesRequest(
                reason=record.feature_value_id,
                notebook_id=record.source,
                details=datahub_v1_notebook_notification_service_pb2.SubscribeNotebookUpdatesRequest.Details(
                    channel=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class PushFeatureValueSourceBankAccountQuery:
    """Hands records to acme.banking.v1.BankAccountQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = banking_v1_bank_account_query_service_pb2_grpc.BankAccountQueryServiceStub(channel)

    async def deliver(self, record: PushFeatureValueSourceRecord) -> None:
        await self.stub.LookupBankAccount(
            banking_v1_bank_account_query_service_pb2.LookupBankAccountRequest(
                bank_account_id=record.correlation_id,
            ),
            timeout=15,
        )


class PushFeatureValueSourceEntityWorkflow:
    """Writes records to acme.featurestore.v1.EntityWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_workflow_service_pb2_grpc.EntityWorkflowServiceStub(channel)

    @retry_transient
    async def deliver(self, record: PushFeatureValueSourceRecord) -> None:
        await self.stub.PauseEntityWorkflow(
            featurestore_v1_entity_workflow_service_pb2.PauseEntityWorkflowRequest(
                entity_id=record.correlation_id,
                reason=record.source,
                details=featurestore_v1_entity_workflow_service_pb2.PauseEntityWorkflowRequest.Details(
                    step=record.feature_value_id,
                ),
            ),
            timeout=15,
        )


class PushFeatureValueSourceLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: PushFeatureValueSourceRecord) -> None:
        log.info("no sink for record %s", record.source)


async def push_feature_value_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueLifecycleService/SuspendFeatureValue and hands what it keeps to the
    sink of its kind.
    """
    origin = featurestore_v1_feature_value_lifecycle_service_pb2_grpc.FeatureValueLifecycleServiceStub(channel)
    got = await origin.SuspendFeatureValue(
        featurestore_v1_feature_value_lifecycle_service_pb2.SuspendFeatureValueRequest(feature_value_id="default-push-feature-value-source"),
        timeout=15,
    )
    record = PushFeatureValueSourceRecord(
        source=normalize(got.feature_value.source),
        feature_value_id=got.feature_value.feature_value_id,
        correlation_id=got.feature_value.correlation_id,
        result_correlation_id=got.result.correlation_id,
    )
    await deliver_push_feature_value_source(channel, "entity-workflow", record)


async def deliver_push_feature_value_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushFeatureValueSourceRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: PushFeatureValueSourceDestination
    match kind:
        case "notebook-notification":
            sink = PushFeatureValueSourceNotebookNotification(channel)
        case "bank-account-query":
            sink = PushFeatureValueSourceBankAccountQuery(channel)
        case "entity-workflow":
            sink = PushFeatureValueSourceEntityWorkflow(channel)
        case _:
            sink = PushFeatureValueSourceLogOnly()
    await sink.deliver(record)
