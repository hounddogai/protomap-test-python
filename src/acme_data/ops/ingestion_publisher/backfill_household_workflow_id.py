"""Backfill household workflow id: reads acme.customers.v1.HouseholdWorkflowService/CancelHouseholdWorkflow and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.budgeting.v1 import budget_query_service_pb2 as budgeting_v1_budget_query_service_pb2
from acme.budgeting.v1 import budget_query_service_pb2_grpc as budgeting_v1_budget_query_service_pb2_grpc
from acme.customers.v1 import consent_record_approval_service_pb2 as customers_v1_consent_record_approval_service_pb2
from acme.customers.v1 import (
    consent_record_approval_service_pb2_grpc as customers_v1_consent_record_approval_service_pb2_grpc,
)
from acme.customers.v1 import household_workflow_service_pb2 as customers_v1_household_workflow_service_pb2
from acme.customers.v1 import household_workflow_service_pb2_grpc as customers_v1_household_workflow_service_pb2_grpc
from acme.featurestore.v1 import entity_lifecycle_service_pb2 as featurestore_v1_entity_lifecycle_service_pb2
from acme.featurestore.v1 import entity_lifecycle_service_pb2_grpc as featurestore_v1_entity_lifecycle_service_pb2_grpc
from acme.labeling.v1 import labeling_task_lifecycle_service_pb2 as labeling_v1_labeling_task_lifecycle_service_pb2
from acme.labeling.v1 import (
    labeling_task_lifecycle_service_pb2_grpc as labeling_v1_labeling_task_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillHouseholdWorkflowIdRecord:
    """What backfill_household_workflow_id keeps of each CancelHouseholdWorkflow response."""

    correlation_id: str
    household_id: str


class BackfillHouseholdWorkflowIdSink(Protocol):
    """Where backfill_household_workflow_id hands each record."""

    async def write(self, record: BackfillHouseholdWorkflowIdRecord) -> None: ...


class BackfillHouseholdWorkflowIdLabelingTaskLifecycle:
    """Passes records to acme.labeling.v1.LabelingTaskLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_lifecycle_service_pb2_grpc.LabelingTaskLifecycleServiceStub(channel)

    async def write(self, record: BackfillHouseholdWorkflowIdRecord) -> None:
        await self.stub.TerminateLabelingTask(
            labeling_v1_labeling_task_lifecycle_service_pb2.TerminateLabelingTaskRequest(
                details=labeling_v1_labeling_task_lifecycle_service_pb2.TerminateLabelingTaskRequest.Details(
                    reason_code=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class BackfillHouseholdWorkflowIdEntityLifecycle:
    """Writes records to acme.featurestore.v1.EntityLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_lifecycle_service_pb2_grpc.EntityLifecycleServiceStub(channel)

    async def write(self, record: BackfillHouseholdWorkflowIdRecord) -> None:
        await self.stub.TerminateEntity(
            featurestore_v1_entity_lifecycle_service_pb2.TerminateEntityRequest(
                entity_id=record.correlation_id,
                details=featurestore_v1_entity_lifecycle_service_pb2.TerminateEntityRequest.Details(
                    reason_code=record.household_id,
                ),
            ),
            timeout=5,
        )


class BackfillHouseholdWorkflowIdConsentRecordApproval:
    """Passes records to acme.customers.v1.ConsentRecordApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_approval_service_pb2_grpc.ConsentRecordApprovalServiceStub(channel)

    async def write(self, record: BackfillHouseholdWorkflowIdRecord) -> None:
        await self.stub.GetConsentRecordApprovalStatus(
            customers_v1_consent_record_approval_service_pb2.GetConsentRecordApprovalStatusRequest(
                consent_record_id=record.correlation_id,
            ),
            timeout=5,
        )


class BackfillHouseholdWorkflowIdBudgetQuery:
    """Passes records to acme.budgeting.v1.BudgetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = budgeting_v1_budget_query_service_pb2_grpc.BudgetQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: BackfillHouseholdWorkflowIdRecord) -> None:
        await self.stub.CountBudgets(
            budgeting_v1_budget_query_service_pb2.CountBudgetsRequest(
                filter=budgeting_v1_budget_query_service_pb2.CountBudgetsRequest.Filter(
                    region=record.household_id,
                    owner_id=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class BackfillHouseholdWorkflowIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: BackfillHouseholdWorkflowIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def backfill_household_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.HouseholdWorkflowService/CancelHouseholdWorkflow and hands what it keeps to the sink
    of its kind.
    """
    reader = customers_v1_household_workflow_service_pb2_grpc.HouseholdWorkflowServiceStub(channel)
    got = await reader.CancelHouseholdWorkflow(
        customers_v1_household_workflow_service_pb2.CancelHouseholdWorkflowRequest(household_id="nightly-backfill-household-workflow-id"),
        timeout=5,
    )
    entry = BackfillHouseholdWorkflowIdRecord(
        correlation_id=normalize(got.result.correlation_id),
        household_id=normalize(got.household.household_id),
    )
    await deliver_backfill_household_workflow_id(channel, "entity-lifecycle", entry)


async def deliver_backfill_household_workflow_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: BackfillHouseholdWorkflowIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: BackfillHouseholdWorkflowIdSink = BackfillHouseholdWorkflowIdLogOnly()
    if kind == "labeling-task-lifecycle":
        sink = BackfillHouseholdWorkflowIdLabelingTaskLifecycle(channel)
    elif kind == "entity-lifecycle":
        sink = BackfillHouseholdWorkflowIdEntityLifecycle(channel)
    elif kind == "consent-record-approval":
        sink = BackfillHouseholdWorkflowIdConsentRecordApproval(channel)
    elif kind == "budget-query":
        sink = BackfillHouseholdWorkflowIdBudgetQuery(channel)
    await sink.write(record)
