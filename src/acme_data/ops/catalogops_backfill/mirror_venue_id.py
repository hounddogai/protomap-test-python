"""Mirror venue id: reads acme.venues.v1.VenueValidationService/NormalizeVenue and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.drivers.v1 import driver_query_service_pb2 as drivers_v1_driver_query_service_pb2
from acme.drivers.v1 import driver_query_service_pb2_grpc as drivers_v1_driver_query_service_pb2_grpc
from acme.modelregistry.v1 import deployment_workflow_service_pb2 as modelregistry_v1_deployment_workflow_service_pb2
from acme.modelregistry.v1 import (
    deployment_workflow_service_pb2_grpc as modelregistry_v1_deployment_workflow_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2 as modelregistry_v1_registered_model_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2_grpc as modelregistry_v1_registered_model_validation_service_pb2_grpc,
)
from acme.venues.v1 import venue_validation_service_pb2 as venues_v1_venue_validation_service_pb2
from acme.venues.v1 import venue_validation_service_pb2_grpc as venues_v1_venue_validation_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorVenueIdRecord:
    """What mirror_venue_id keeps of each NormalizeVenue response."""

    reference_id: str
    status: str


class MirrorVenueIdSink(Protocol):
    """Where mirror_venue_id hands each record."""

    async def apply(self, record: MirrorVenueIdRecord) -> None: ...


class MirrorVenueIdDeploymentWorkflow:
    """Writes records to acme.modelregistry.v1.DeploymentWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_workflow_service_pb2_grpc.DeploymentWorkflowServiceStub(channel)

    async def apply(self, record: MirrorVenueIdRecord) -> None:
        await self.stub.ListDeploymentWorkflows(
            modelregistry_v1_deployment_workflow_service_pb2.ListDeploymentWorkflowsRequest(
                filter=modelregistry_v1_deployment_workflow_service_pb2.ListDeploymentWorkflowsRequest.Filter(
                    query=record.reference_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
            ),
            timeout=10,
        )


class MirrorVenueIdDriverQuery:
    """Sends records to acme.drivers.v1.DriverQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = drivers_v1_driver_query_service_pb2_grpc.DriverQueryServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorVenueIdRecord) -> None:
        await self.stub.SummarizeDrivers(
            drivers_v1_driver_query_service_pb2.SummarizeDriversRequest(
                reason=record.status,
                driver_id=record.reference_id,
            ),
            timeout=10,
        )


class MirrorVenueIdRegisteredModelValidation:
    """Writes records to acme.modelregistry.v1.RegisteredModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_validation_service_pb2_grpc.RegisteredModelValidationServiceStub(
            channel,
        )

    async def apply(self, record: MirrorVenueIdRecord) -> None:
        await self.stub.ScoreRegisteredModel(
            modelregistry_v1_registered_model_validation_service_pb2.ScoreRegisteredModelRequest(
                details=modelregistry_v1_registered_model_validation_service_pb2.ScoreRegisteredModelRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=10,
        )


class MirrorVenueIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: MirrorVenueIdRecord) -> None:
        log.info("no sink for record %s", record.reference_id)


async def mirror_venue_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.venues.v1.VenueValidationService/NormalizeVenue and hands what it keeps to the sink of its kind."""
    reader = venues_v1_venue_validation_service_pb2_grpc.VenueValidationServiceStub(channel)
    reply = await reader.NormalizeVenue(
        venues_v1_venue_validation_service_pb2.NormalizeVenueRequest(reason="live-mirror-venue-id"),
        timeout=10,
    )
    record = MirrorVenueIdRecord(
        reference_id=reply.outcome.reference_id,
        status=reply.outcome.status,
    )
    await dispatch_mirror_venue_id(channel, "registered-model-validation", record)


async def dispatch_mirror_venue_id(channel: grpc.aio.Channel, kind: str, record: MirrorVenueIdRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = MirrorVenueIdLogOnly().apply
    if kind == "deployment-workflow":
        write = MirrorVenueIdDeploymentWorkflow(channel).apply
    elif kind == "driver-query":
        write = MirrorVenueIdDriverQuery(channel).apply
    elif kind == "registered-model-validation":
        write = MirrorVenueIdRegisteredModelValidation(channel).apply
    await write(record)
