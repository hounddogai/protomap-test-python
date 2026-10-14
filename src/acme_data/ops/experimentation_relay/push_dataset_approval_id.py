"""Push dataset approval id: reads acme.datasets.v1.DatasetApprovalService/DelegateDatasetApproval and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.audit.v1 import audit_event_service_pb2 as audit_v1_audit_event_service_pb2
from acme.audit.v1 import audit_event_service_pb2_grpc as audit_v1_audit_event_service_pb2_grpc
from acme.datasets.v1 import dataset_approval_service_pb2 as datasets_v1_dataset_approval_service_pb2
from acme.datasets.v1 import dataset_approval_service_pb2_grpc as datasets_v1_dataset_approval_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.labeling.v1 import labeling_task_calculation_service_pb2 as labeling_v1_labeling_task_calculation_service_pb2
from acme.labeling.v1 import (
    labeling_task_calculation_service_pb2_grpc as labeling_v1_labeling_task_calculation_service_pb2_grpc,
)
from acme.lending.v1 import lending_pb2 as lending_v1_lending_pb2
from acme.lending.v1 import loan_application_service_pb2 as lending_v1_loan_application_service_pb2
from acme.lending.v1 import loan_application_service_pb2_grpc as lending_v1_loan_application_service_pb2_grpc


@dataclass(frozen=True)
class PushDatasetApprovalIdRecord:
    """What push_dataset_approval_id keeps of each DelegateDatasetApproval response."""

    dataset_id: str
    message: str


class PushDatasetApprovalIdDestination(Protocol):
    """Where push_dataset_approval_id hands each record."""

    async def write(self, record: PushDatasetApprovalIdRecord) -> None: ...


class PushDatasetApprovalIdLabelingTaskCalculation:
    """Hands records to acme.labeling.v1.LabelingTaskCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_calculation_service_pb2_grpc.LabelingTaskCalculationServiceStub(channel)

    async def write(self, record: PushDatasetApprovalIdRecord) -> None:
        await self.stub.RecalculateLabelingTasks(
            labeling_v1_labeling_task_calculation_service_pb2.RecalculateLabelingTasksRequest(
                labeling_task=labeling_v1_labeling_pb2.LabelingTask(labeling_task_id=record.message),
                details=labeling_v1_labeling_task_calculation_service_pb2.RecalculateLabelingTasksRequest.Details(
                    currency_code=record.dataset_id,
                ),
            ),
            timeout=15,
        )


class PushDatasetApprovalIdLoanApplication:
    """Passes records to acme.lending.v1.LoanApplicationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lending_v1_loan_application_service_pb2_grpc.LoanApplicationServiceStub(channel)

    async def write(self, record: PushDatasetApprovalIdRecord) -> None:
        await self.stub.CloneLoanApplication(
            lending_v1_loan_application_service_pb2.CloneLoanApplicationRequest(
                loan_application=lending_v1_lending_pb2.LoanApplication(number=record.message),
            ),
            timeout=15,
        )


class PushDatasetApprovalIdAuditEvent:
    """Writes records to acme.audit.v1.AuditEventService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = audit_v1_audit_event_service_pb2_grpc.AuditEventServiceStub(channel)

    async def write(self, record: PushDatasetApprovalIdRecord) -> None:
        await self.stub.ListAuditEvents(
            audit_v1_audit_event_service_pb2.ListAuditEventsRequest(
                filter=audit_v1_audit_event_service_pb2.ListAuditEventsRequest.Filter(region=record.message),
            ),
            timeout=15,
        )


async def push_dataset_approval_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetApprovalService/DelegateDatasetApproval and hands what it keeps to the sink of
    its kind.
    """
    reader = datasets_v1_dataset_approval_service_pb2_grpc.DatasetApprovalServiceStub(channel)
    reply = await reader.DelegateDatasetApproval(
        datasets_v1_dataset_approval_service_pb2.DelegateDatasetApprovalRequest(dataset_id="live-push-dataset-approval-id"),
        timeout=15,
    )
    record = PushDatasetApprovalIdRecord(
        dataset_id=reply.dataset.dataset_id,
        message=reply.outcome.message,
    )
    await act_on_push_dataset_approval_id(channel, "loan-application", record)


async def act_on_push_dataset_approval_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushDatasetApprovalIdRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "labeling-task-calculation": lambda: PushDatasetApprovalIdLabelingTaskCalculation(channel).write(record),
        "loan-application": lambda: PushDatasetApprovalIdLoanApplication(channel).write(record),
        "audit-event": lambda: PushDatasetApprovalIdAuditEvent(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
