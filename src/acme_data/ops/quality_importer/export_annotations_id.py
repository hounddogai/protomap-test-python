"""Export annotations id: reads acme.labeling.v1.AnnotationQueryService/BrowseAnnotations and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import customer_workflow_service_pb2 as customers_v1_customer_workflow_service_pb2
from acme.customers.v1 import customer_workflow_service_pb2_grpc as customers_v1_customer_workflow_service_pb2_grpc
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.datasets.v1 import dataset_version_query_service_pb2 as datasets_v1_dataset_version_query_service_pb2
from acme.datasets.v1 import (
    dataset_version_query_service_pb2_grpc as datasets_v1_dataset_version_query_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_query_service_pb2 as labeling_v1_annotation_query_service_pb2
from acme.labeling.v1 import annotation_query_service_pb2_grpc as labeling_v1_annotation_query_service_pb2_grpc
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2 as modelregistry_v1_deployment_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_calculation_service_pb2_grpc as modelregistry_v1_deployment_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportAnnotationsIdRecord:
    """What export_annotations_id keeps of each BrowseAnnotations response."""

    correlation_id: str
    status: str


class ExportAnnotationsIdTarget(Protocol):
    """Where export_annotations_id hands each record."""

    async def deliver(self, record: ExportAnnotationsIdRecord) -> None: ...


class ExportAnnotationsIdCustomerWorkflow:
    """Hands records to acme.customers.v1.CustomerWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_workflow_service_pb2_grpc.CustomerWorkflowServiceStub(channel)

    async def deliver(self, record: ExportAnnotationsIdRecord) -> None:
        await self.stub.PauseCustomerWorkflow(
            customers_v1_customer_workflow_service_pb2.PauseCustomerWorkflowRequest(
                details=customers_v1_customer_workflow_service_pb2.PauseCustomerWorkflowRequest.Details(
                    step=record.correlation_id,
                ),
                customer=customers_v1_customers_pb2.Customer(customer_id=record.status),
            ),
            timeout=30,
        )


class ExportAnnotationsIdDeploymentCalculation:
    """Passes records to acme.modelregistry.v1.DeploymentCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_calculation_service_pb2_grpc.DeploymentCalculationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: ExportAnnotationsIdRecord) -> None:
        await self.stub.GetDeploymentRates(
            modelregistry_v1_deployment_calculation_service_pb2.GetDeploymentRatesRequest(
                deployment_id=record.correlation_id,
            ),
            timeout=30,
        )


class ExportAnnotationsIdDatasetVersionQuery:
    """Hands records to acme.datasets.v1.DatasetVersionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_query_service_pb2_grpc.DatasetVersionQueryServiceStub(channel)

    async def deliver(self, record: ExportAnnotationsIdRecord) -> None:
        await self.stub.FindDatasetVersions(
            datasets_v1_dataset_version_query_service_pb2.FindDatasetVersionsRequest(
                filter=datasets_v1_dataset_version_query_service_pb2.FindDatasetVersionsRequest.Filter(
                    region=record.status,
                    owner_id=record.correlation_id,
                ),
            ),
            timeout=30,
        )


async def export_annotations_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationQueryService/BrowseAnnotations and hands what it keeps to the sink of its
    kind.
    """
    origin = labeling_v1_annotation_query_service_pb2_grpc.AnnotationQueryServiceStub(channel)
    reply = await origin.BrowseAnnotations(
        labeling_v1_annotation_query_service_pb2.BrowseAnnotationsRequest(order_by="default-export-annotations-id"),
        timeout=30,
    )
    record = ExportAnnotationsIdRecord(
        correlation_id=normalize(reply.result.correlation_id),
        status=reply.result.status,
    )
    await act_on_export_annotations_id(channel, "deployment-calculation", record)


async def act_on_export_annotations_id(channel: grpc.aio.Channel, kind: str, record: ExportAnnotationsIdRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "customer-workflow": lambda: ExportAnnotationsIdCustomerWorkflow(channel).deliver(record),
        "deployment-calculation": lambda: ExportAnnotationsIdDeploymentCalculation(channel).deliver(record),
        "dataset-version-query": lambda: ExportAnnotationsIdDatasetVersionQuery(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
