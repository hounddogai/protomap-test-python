"""Relay supplier id: reads acme.suppliers.v1.SupplierService/CreateSupplier and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.modelregistry.v1 import model_version_sync_service_pb2 as modelregistry_v1_model_version_sync_service_pb2
from acme.modelregistry.v1 import (
    model_version_sync_service_pb2_grpc as modelregistry_v1_model_version_sync_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.suppliers.v1 import supplier_service_pb2 as suppliers_v1_supplier_service_pb2
from acme.suppliers.v1 import supplier_service_pb2_grpc as suppliers_v1_supplier_service_pb2_grpc
from acme.venues.v1 import venue_validation_service_pb2 as venues_v1_venue_validation_service_pb2
from acme.venues.v1 import venue_validation_service_pb2_grpc as venues_v1_venue_validation_service_pb2_grpc
from acme.venues.v1 import venues_pb2 as venues_v1_venues_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelaySupplierIdRecord:
    """What relay_supplier_id keeps of each CreateSupplier response."""

    supplier_id: str
    message: str
    correlation_id: str


class RelaySupplierIdSink(Protocol):
    """Where relay_supplier_id hands each record."""

    async def apply(self, record: RelaySupplierIdRecord) -> None: ...


class RelaySupplierIdModelVersionSync:
    """Writes records to acme.modelregistry.v1.ModelVersionSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_sync_service_pb2_grpc.ModelVersionSyncServiceStub(channel)

    @retry_transient
    async def apply(self, record: RelaySupplierIdRecord) -> None:
        await self.stub.ReconcileModelVersions(
            modelregistry_v1_model_version_sync_service_pb2.ReconcileModelVersionsRequest(
                model_version=modelregistry_v1_modelregistry_pb2.ModelVersion(correlation_id=record.correlation_id),
                details=modelregistry_v1_model_version_sync_service_pb2.ReconcileModelVersionsRequest.Details(
                    resolution=record.supplier_id,
                    peer_region=record.message,
                ),
            ),
            timeout=5,
        )


class RelaySupplierIdVenueValidation:
    """Sends records to acme.venues.v1.VenueValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = venues_v1_venue_validation_service_pb2_grpc.VenueValidationServiceStub(channel)

    @retry_transient
    async def apply(self, record: RelaySupplierIdRecord) -> None:
        await self.stub.NormalizeVenue(
            venues_v1_venue_validation_service_pb2.NormalizeVenueRequest(
                venue=venues_v1_venues_pb2.Venue(venue_id=record.correlation_id),
                details=venues_v1_venue_validation_service_pb2.NormalizeVenueRequest.Details(locale=record.supplier_id),
            ),
            timeout=5,
        )


async def relay_supplier_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.suppliers.v1.SupplierService/CreateSupplier and hands what it keeps to the sink of its kind."""
    reader = suppliers_v1_supplier_service_pb2_grpc.SupplierServiceStub(channel)
    found = await reader.CreateSupplier(
        suppliers_v1_supplier_service_pb2.CreateSupplierRequest(request_id="nightly-relay-supplier-id"),
        timeout=5,
    )
    item = RelaySupplierIdRecord(
        supplier_id=normalize(found.supplier.supplier_id),
        message=found.result.message,
        correlation_id=found.result.correlation_id,
    )
    sinks: dict[str, RelaySupplierIdSink] = {
        "model-version-sync": RelaySupplierIdModelVersionSync(channel),
        "venue-validation": RelaySupplierIdVenueValidation(channel),
    }
    await route_relay_supplier_id(item, "venue-validation", sinks)


async def route_relay_supplier_id(
    record: RelaySupplierIdRecord,
    kind: str,
    sinks: dict[str,
    RelaySupplierIdSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.apply(record)
