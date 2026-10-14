"""Hand off admission message: reads acme.admissions.v1.AdmissionService/CreateAdmission and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_service_pb2 as admissions_v1_admission_service_pb2
from acme.admissions.v1 import admission_service_pb2_grpc as admissions_v1_admission_service_pb2_grpc
from acme.datasets.v1 import dataset_version_workflow_service_pb2 as datasets_v1_dataset_version_workflow_service_pb2
from acme.datasets.v1 import (
    dataset_version_workflow_service_pb2_grpc as datasets_v1_dataset_version_workflow_service_pb2_grpc,
)
from acme.datasets.v1 import datasets_pb2 as datasets_v1_datasets_pb2
from acme.edgegateway.v1 import route_binding_query_service_pb2 as edgegateway_v1_route_binding_query_service_pb2
from acme.edgegateway.v1 import (
    route_binding_query_service_pb2_grpc as edgegateway_v1_route_binding_query_service_pb2_grpc,
)


@dataclass(frozen=True)
class HandOffAdmissionMessageRecord:
    """What hand_off_admission_message keeps of each CreateAdmission response."""

    message: str
    correlation_id: str
    admission_id: str
    admission_correlation_id: str


class HandOffAdmissionMessageTarget(Protocol):
    """Where hand_off_admission_message hands each record."""

    async def write(self, record: HandOffAdmissionMessageRecord) -> None: ...


class HandOffAdmissionMessageRouteBindingQuery:
    """Writes records to acme.edgegateway.v1.RouteBindingQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = edgegateway_v1_route_binding_query_service_pb2_grpc.RouteBindingQueryServiceStub(channel)

    async def write(self, record: HandOffAdmissionMessageRecord) -> None:
        await self.stub.PeekRouteBinding(
            edgegateway_v1_route_binding_query_service_pb2.PeekRouteBindingRequest(
                route_binding_id=record.admission_correlation_id,
            ),
            timeout=5,
        )


class HandOffAdmissionMessageDatasetVersionWorkflow:
    """Sends records to acme.datasets.v1.DatasetVersionWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_workflow_service_pb2_grpc.DatasetVersionWorkflowServiceStub(channel)

    async def write(self, record: HandOffAdmissionMessageRecord) -> None:
        await self.stub.CancelDatasetVersionWorkflow(
            datasets_v1_dataset_version_workflow_service_pb2.CancelDatasetVersionWorkflowRequest(
                dataset_version=datasets_v1_datasets_pb2.DatasetVersion(correlation_id=record.admission_correlation_id),
                details=datasets_v1_dataset_version_workflow_service_pb2.CancelDatasetVersionWorkflowRequest.Details(
                    initiated_by=record.message,
                ),
            ),
            timeout=5,
        )


async def hand_off_admission_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.admissions.v1.AdmissionService/CreateAdmission and hands what it keeps to the sink of its kind."""
    source = admissions_v1_admission_service_pb2_grpc.AdmissionServiceStub(channel)
    reply = await source.CreateAdmission(
        admissions_v1_admission_service_pb2.CreateAdmissionRequest(request_id="live-hand-off-admission-message"),
        timeout=5,
    )
    entry = HandOffAdmissionMessageRecord(
        message=reply.result.message,
        correlation_id=reply.result.correlation_id,
        admission_id=reply.admission.admission_id,
        admission_correlation_id=reply.admission.correlation_id,
    )
    await act_on_hand_off_admission_message(channel, "route-binding-query", entry)


async def act_on_hand_off_admission_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffAdmissionMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "route-binding-query": lambda: HandOffAdmissionMessageRouteBindingQuery(channel).write(record),
        "dataset-version-workflow": lambda: HandOffAdmissionMessageDatasetVersionWorkflow(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
