"""Route labeling task message: reads acme.labeling.v1.LabelingTaskApprovalService/SubmitLabelingTask and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import customer_workflow_service_pb2 as customers_v1_customer_workflow_service_pb2
from acme.customers.v1 import customer_workflow_service_pb2_grpc as customers_v1_customer_workflow_service_pb2_grpc
from acme.labeling.v1 import labeling_task_approval_service_pb2 as labeling_v1_labeling_task_approval_service_pb2
from acme.labeling.v1 import (
    labeling_task_approval_service_pb2_grpc as labeling_v1_labeling_task_approval_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_validation_service_pb2 as lineage_v1_lineage_node_validation_service_pb2
from acme.lineage.v1 import (
    lineage_node_validation_service_pb2_grpc as lineage_v1_lineage_node_validation_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.modelregistry.v1 import deployment_workflow_service_pb2 as modelregistry_v1_deployment_workflow_service_pb2
from acme.modelregistry.v1 import (
    deployment_workflow_service_pb2_grpc as modelregistry_v1_deployment_workflow_service_pb2_grpc,
)
from acme.venues.v1 import venue_validation_service_pb2 as venues_v1_venue_validation_service_pb2
from acme.venues.v1 import venue_validation_service_pb2_grpc as venues_v1_venue_validation_service_pb2_grpc
from acme.venues.v1 import venues_pb2 as venues_v1_venues_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteLabelingTaskMessageRecord:
    """What route_labeling_task_message keeps of each SubmitLabelingTask response."""

    message: str
    status: str


class RouteLabelingTaskMessageTarget(Protocol):
    """Where route_labeling_task_message hands each record."""

    async def forward(self, record: RouteLabelingTaskMessageRecord) -> None: ...


class RouteLabelingTaskMessageLineageNodeValidation:
    """Writes records to acme.lineage.v1.LineageNodeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_validation_service_pb2_grpc.LineageNodeValidationServiceStub(channel)

    async def forward(self, record: RouteLabelingTaskMessageRecord) -> None:
        await self.stub.CheckLineageNodeEligibility(
            lineage_v1_lineage_node_validation_service_pb2.CheckLineageNodeEligibilityRequest(
                reason=record.status,
                lineage_node=lineage_v1_lineage_pb2.LineageNode(parent_id=record.message),
            ),
            timeout=10,
        )


class RouteLabelingTaskMessageDeploymentWorkflow:
    """Hands records to acme.modelregistry.v1.DeploymentWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_workflow_service_pb2_grpc.DeploymentWorkflowServiceStub(channel)

    async def forward(self, record: RouteLabelingTaskMessageRecord) -> None:
        await self.stub.SignalDeploymentWorkflow(
            modelregistry_v1_deployment_workflow_service_pb2.SignalDeploymentWorkflowRequest(
                details=modelregistry_v1_deployment_workflow_service_pb2.SignalDeploymentWorkflowRequest.Details(
                    initiated_by=record.status,
                ),
            ),
            timeout=10,
        )


class RouteLabelingTaskMessageCustomerWorkflow:
    """Hands records to acme.customers.v1.CustomerWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_workflow_service_pb2_grpc.CustomerWorkflowServiceStub(channel)

    async def forward(self, record: RouteLabelingTaskMessageRecord) -> None:
        await self.stub.SignalCustomerWorkflow(
            customers_v1_customer_workflow_service_pb2.SignalCustomerWorkflowRequest(
                details=customers_v1_customer_workflow_service_pb2.SignalCustomerWorkflowRequest.Details(
                    initiated_by=record.status,
                ),
            ),
            timeout=10,
        )


class RouteLabelingTaskMessageVenueValidation:
    """Writes records to acme.venues.v1.VenueValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = venues_v1_venue_validation_service_pb2_grpc.VenueValidationServiceStub(channel)

    @retry_transient
    async def forward(self, record: RouteLabelingTaskMessageRecord) -> None:
        await self.stub.NormalizeVenue(
            venues_v1_venue_validation_service_pb2.NormalizeVenueRequest(
                venue=venues_v1_venues_pb2.Venue(venue_id=record.message),
            ),
            timeout=10,
        )


class RouteLabelingTaskMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: RouteLabelingTaskMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def route_labeling_task_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelingTaskApprovalService/SubmitLabelingTask and hands what it keeps to the sink of
    its kind.
    """
    source = labeling_v1_labeling_task_approval_service_pb2_grpc.LabelingTaskApprovalServiceStub(channel)
    found = await source.SubmitLabelingTask(
        labeling_v1_labeling_task_approval_service_pb2.SubmitLabelingTaskRequest(labeling_task_id="live-route-labeling-task-message"),
        timeout=10,
    )
    record = RouteLabelingTaskMessageRecord(
        message=normalize(found.result.message),
        status=normalize(found.outcome.status),
    )
    await dispatch_route_labeling_task_message(channel, "venue-validation", record)


async def dispatch_route_labeling_task_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteLabelingTaskMessageRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = RouteLabelingTaskMessageLogOnly().forward
    if kind == "lineage-node-validation":
        write = RouteLabelingTaskMessageLineageNodeValidation(channel).forward
    elif kind == "deployment-workflow":
        write = RouteLabelingTaskMessageDeploymentWorkflow(channel).forward
    elif kind == "customer-workflow":
        write = RouteLabelingTaskMessageCustomerWorkflow(channel).forward
    elif kind == "venue-validation":
        write = RouteLabelingTaskMessageVenueValidation(channel).forward
    await write(record)
