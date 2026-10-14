"""Relay dataset status: reads acme.datasets.v1.DatasetValidationService/ValidateDataset and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_event_workflow_service_pb2 as analytics_v1_analytics_event_workflow_service_pb2
from acme.analytics.v1 import (
    analytics_event_workflow_service_pb2_grpc as analytics_v1_analytics_event_workflow_service_pb2_grpc,
)
from acme.concessions.v1 import concession_stand_service_pb2 as concessions_v1_concession_stand_service_pb2
from acme.concessions.v1 import concession_stand_service_pb2_grpc as concessions_v1_concession_stand_service_pb2_grpc
from acme.concessions.v1 import concessions_pb2 as concessions_v1_concessions_pb2
from acme.datasets.v1 import dataset_validation_service_pb2 as datasets_v1_dataset_validation_service_pb2
from acme.datasets.v1 import dataset_validation_service_pb2_grpc as datasets_v1_dataset_validation_service_pb2_grpc
from acme.helpdesk.v1 import ticket_service_pb2 as helpdesk_v1_ticket_service_pb2
from acme.helpdesk.v1 import ticket_service_pb2_grpc as helpdesk_v1_ticket_service_pb2_grpc
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2 as modelregistry_v1_model_version_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2_grpc as modelregistry_v1_model_version_lifecycle_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayDatasetStatusRecord:
    """What relay_dataset_status keeps of each ValidateDataset response."""

    status: str
    name: str
    dataset_id: str
    code: str


class RelayDatasetStatusWriter(Protocol):
    """Where relay_dataset_status hands each record."""

    async def write(self, record: RelayDatasetStatusRecord) -> None: ...


class RelayDatasetStatusTicket:
    """Sends records to acme.helpdesk.v1.TicketService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = helpdesk_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)

    @retry_transient
    async def write(self, record: RelayDatasetStatusRecord) -> None:
        await self.stub.ListTickets(
            helpdesk_v1_ticket_service_pb2.ListTicketsRequest(
                filter=helpdesk_v1_ticket_service_pb2.ListTicketsRequest.Filter(region=record.dataset_id),
                order_by=record.code,
            ),
            timeout=30,
        )


class RelayDatasetStatusAnalyticsEventWorkflow:
    """Hands records to acme.analytics.v1.AnalyticsEventWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_event_workflow_service_pb2_grpc.AnalyticsEventWorkflowServiceStub(channel)

    @retry_transient
    async def write(self, record: RelayDatasetStatusRecord) -> None:
        await self.stub.InspectAnalyticsEventWorkflow(
            analytics_v1_analytics_event_workflow_service_pb2.InspectAnalyticsEventWorkflowRequest(
                analytics_event_id=record.dataset_id,
            ),
            timeout=30,
        )


class RelayDatasetStatusModelVersionLifecycle:
    """Hands records to acme.modelregistry.v1.ModelVersionLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_lifecycle_service_pb2_grpc.ModelVersionLifecycleServiceStub(channel)

    async def write(self, record: RelayDatasetStatusRecord) -> None:
        await self.stub.ScheduleModelVersionExpiry(
            modelregistry_v1_model_version_lifecycle_service_pb2.ScheduleModelVersionExpiryRequest(
                model_version=modelregistry_v1_modelregistry_pb2.ModelVersion(model_version_id=record.name),
            ),
            timeout=30,
        )


class RelayDatasetStatusConcessionStand:
    """Hands records to acme.concessions.v1.ConcessionStandService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = concessions_v1_concession_stand_service_pb2_grpc.ConcessionStandServiceStub(channel)

    async def write(self, record: RelayDatasetStatusRecord) -> None:
        await self.stub.CreateConcessionStand(
            concessions_v1_concession_stand_service_pb2.CreateConcessionStandRequest(
                concession_stand=concessions_v1_concessions_pb2.ConcessionStand(
                    code=record.status,
                    concession_stand_id=record.dataset_id,
                ),
                request_id=record.name,
            ),
            timeout=30,
        )


async def relay_dataset_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DatasetValidationService/ValidateDataset and hands what it keeps to the sink of its
    kind.
    """
    upstream = datasets_v1_dataset_validation_service_pb2_grpc.DatasetValidationServiceStub(channel)
    got = await upstream.ValidateDataset(
        datasets_v1_dataset_validation_service_pb2.ValidateDatasetRequest(dataset_id="nightly-relay-dataset-status"),
        timeout=30,
    )
    record = RelayDatasetStatusRecord(
        status=got.outcome.status,
        name=got.dataset.name,
        dataset_id=got.dataset.dataset_id,
        code=normalize(got.dataset.code),
    )
    await act_on_relay_dataset_status(channel, "model-version-lifecycle", record)


async def act_on_relay_dataset_status(channel: grpc.aio.Channel, kind: str, record: RelayDatasetStatusRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "ticket": lambda: RelayDatasetStatusTicket(channel).write(record),
        "analytics-event-workflow": lambda: RelayDatasetStatusAnalyticsEventWorkflow(channel).write(record),
        "model-version-lifecycle": lambda: RelayDatasetStatusModelVersionLifecycle(channel).write(record),
        "concession-stand": lambda: RelayDatasetStatusConcessionStand(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
