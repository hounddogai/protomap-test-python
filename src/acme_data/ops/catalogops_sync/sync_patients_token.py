"""Sync patients token: reads acme.patients.v1.PatientService/SearchPatients and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.broadcasts.v1 import broadcast_service_pb2 as broadcasts_v1_broadcast_service_pb2
from acme.broadcasts.v1 import broadcast_service_pb2_grpc as broadcasts_v1_broadcast_service_pb2_grpc
from acme.broadcasts.v1 import broadcasts_pb2 as broadcasts_v1_broadcasts_pb2
from acme.fleet.v1 import fleet_pb2 as fleet_v1_fleet_pb2
from acme.fleet.v1 import vehicle_service_pb2 as fleet_v1_vehicle_service_pb2
from acme.fleet.v1 import vehicle_service_pb2_grpc as fleet_v1_vehicle_service_pb2_grpc
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2 as modelregistry_v1_registered_model_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2_grpc as modelregistry_v1_registered_model_approval_service_pb2_grpc,
)
from acme.patients.v1 import patient_service_pb2 as patients_v1_patient_service_pb2
from acme.patients.v1 import patient_service_pb2_grpc as patients_v1_patient_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncPatientsTokenRecord:
    """What sync_patients_token keeps of each SearchPatients response."""

    next_page_token: str
    correlation_id: str
    message: str


class SyncPatientsTokenDestination(Protocol):
    """Where sync_patients_token hands each record."""

    async def send(self, record: SyncPatientsTokenRecord) -> None: ...


class SyncPatientsTokenVehicle:
    """Passes records to acme.fleet.v1.VehicleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fleet_v1_vehicle_service_pb2_grpc.VehicleServiceStub(channel)

    async def send(self, record: SyncPatientsTokenRecord) -> None:
        await self.stub.CreateVehicle(
            fleet_v1_vehicle_service_pb2.CreateVehicleRequest(
                vehicle=fleet_v1_fleet_pb2.Vehicle(code=record.correlation_id),
            ),
            timeout=5,
        )


class SyncPatientsTokenBroadcast:
    """Hands records to acme.broadcasts.v1.BroadcastService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = broadcasts_v1_broadcast_service_pb2_grpc.BroadcastServiceStub(channel)

    async def send(self, record: SyncPatientsTokenRecord) -> None:
        await self.stub.CreateBroadcast(
            broadcasts_v1_broadcast_service_pb2.CreateBroadcastRequest(
                broadcast=broadcasts_v1_broadcasts_pb2.Broadcast(
                    title=record.correlation_id,
                    broadcast_id=record.message,
                ),
                request_id=record.next_page_token,
            ),
            timeout=5,
        )


class SyncPatientsTokenRegisteredModelApproval:
    """Sends records to acme.modelregistry.v1.RegisteredModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_approval_service_pb2_grpc.RegisteredModelApprovalServiceStub(
            channel,
        )

    async def send(self, record: SyncPatientsTokenRecord) -> None:
        await self.stub.RecallRegisteredModel(
            modelregistry_v1_registered_model_approval_service_pb2.RecallRegisteredModelRequest(
                registered_model_id=record.next_page_token,
                details=modelregistry_v1_registered_model_approval_service_pb2.RecallRegisteredModelRequest.Details(
                    comment=record.correlation_id,
                ),
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(code=record.message),
            ),
            timeout=5,
        )


class SyncPatientsTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: SyncPatientsTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def sync_patients_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.patients.v1.PatientService/SearchPatients and hands what it keeps to the sink of its kind."""
    reader = patients_v1_patient_service_pb2_grpc.PatientServiceStub(channel)
    got = await reader.SearchPatients(
        patients_v1_patient_service_pb2.SearchPatientsRequest(order_by="current-sync-patients-token"),
        timeout=5,
    )
    row = SyncPatientsTokenRecord(
        next_page_token=got.page_info.next_page_token,
        correlation_id=got.result.correlation_id,
        message=got.result.message,
    )
    await dispatch_sync_patients_token(channel, "registered-model-approval", row)


async def dispatch_sync_patients_token(channel: grpc.aio.Channel, kind: str, record: SyncPatientsTokenRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = SyncPatientsTokenLogOnly().send
    if kind == "vehicle":
        write = SyncPatientsTokenVehicle(channel).send
    elif kind == "broadcast":
        write = SyncPatientsTokenBroadcast(channel).send
    elif kind == "registered-model-approval":
        write = SyncPatientsTokenRegisteredModelApproval(channel).send
    await write(record)
