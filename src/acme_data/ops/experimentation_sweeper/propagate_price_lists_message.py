"""Propagate price lists message: reads acme.pricing.v1.PriceListQueryService/CountPriceLists and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import detector_query_service_pb2 as anomalies_v1_detector_query_service_pb2
from acme.anomalies.v1 import detector_query_service_pb2_grpc as anomalies_v1_detector_query_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_import_service_pb2 as lineage_v1_lineage_edge_import_service_pb2
from acme.lineage.v1 import lineage_edge_import_service_pb2_grpc as lineage_v1_lineage_edge_import_service_pb2_grpc
from acme.modelregistry.v1 import model_version_sync_service_pb2 as modelregistry_v1_model_version_sync_service_pb2
from acme.modelregistry.v1 import (
    model_version_sync_service_pb2_grpc as modelregistry_v1_model_version_sync_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_calculation_service_pb2 as modelregistry_v1_registered_model_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_calculation_service_pb2_grpc as modelregistry_v1_registered_model_calculation_service_pb2_grpc,
)
from acme.pricing.v1 import price_list_query_service_pb2 as pricing_v1_price_list_query_service_pb2
from acme.pricing.v1 import price_list_query_service_pb2_grpc as pricing_v1_price_list_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagatePriceListsMessageRecord:
    """What propagate_price_lists_message keeps of each CountPriceLists response."""

    message: str
    correlation_id: str
    status: str


class PropagatePriceListsMessageDestination(Protocol):
    """Where propagate_price_lists_message hands each record."""

    async def send(self, record: PropagatePriceListsMessageRecord) -> None: ...


class PropagatePriceListsMessageDetectorQuery:
    """Writes records to acme.anomalies.v1.DetectorQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_query_service_pb2_grpc.DetectorQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: PropagatePriceListsMessageRecord) -> None:
        await self.stub.PeekDetector(
            anomalies_v1_detector_query_service_pb2.PeekDetectorRequest(
                detector_id=record.status,
            ),
            timeout=5,
        )


class PropagatePriceListsMessageLineageEdgeImport:
    """Sends records to acme.lineage.v1.LineageEdgeImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_import_service_pb2_grpc.LineageEdgeImportServiceStub(channel)

    @retry_transient
    async def send(self, record: PropagatePriceListsMessageRecord) -> None:
        await self.stub.ListLineageEdgeImports(
            lineage_v1_lineage_edge_import_service_pb2.ListLineageEdgeImportsRequest(
                order_by=record.correlation_id,
                filter=lineage_v1_lineage_edge_import_service_pb2.ListLineageEdgeImportsRequest.Filter(
                    query=record.status,
                ),
            ),
            timeout=5,
        )


class PropagatePriceListsMessageRegisteredModelCalculation:
    """Hands records to acme.modelregistry.v1.RegisteredModelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_calculation_service_pb2_grpc.RegisteredModelCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def send(self, record: PropagatePriceListsMessageRecord) -> None:
        await self.stub.GetRegisteredModelRates(
            modelregistry_v1_registered_model_calculation_service_pb2.GetRegisteredModelRatesRequest(
                registered_model_id=record.status,
            ),
            timeout=5,
        )


class PropagatePriceListsMessageModelVersionSync:
    """Passes records to acme.modelregistry.v1.ModelVersionSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_sync_service_pb2_grpc.ModelVersionSyncServiceStub(channel)

    async def send(self, record: PropagatePriceListsMessageRecord) -> None:
        await self.stub.ReconcileModelVersions(
            modelregistry_v1_model_version_sync_service_pb2.ReconcileModelVersionsRequest(
                details=modelregistry_v1_model_version_sync_service_pb2.ReconcileModelVersionsRequest.Details(
                    resolution=record.message,
                ),
            ),
            timeout=5,
        )


async def propagate_price_lists_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.pricing.v1.PriceListQueryService/CountPriceLists and hands what it keeps to the sink of its kind."""
    upstream = pricing_v1_price_list_query_service_pb2_grpc.PriceListQueryServiceStub(channel)
    found = await upstream.CountPriceLists(
        pricing_v1_price_list_query_service_pb2.CountPriceListsRequest(order_by="live-propagate-price-lists-message"),
        timeout=5,
    )
    item = PropagatePriceListsMessageRecord(
        message=normalize(found.result.message),
        correlation_id=found.result.correlation_id,
        status=found.result.status,
    )
    await act_on_propagate_price_lists_message(channel, "detector-query", item)


async def act_on_propagate_price_lists_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagatePriceListsMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "detector-query": lambda: PropagatePriceListsMessageDetectorQuery(channel).send(record),
        "lineage-edge-import": lambda: PropagatePriceListsMessageLineageEdgeImport(channel).send(record),
        "registered-model-calculation": lambda: PropagatePriceListsMessageRegisteredModelCalculation(channel).send(record),
        "model-version-sync": lambda: PropagatePriceListsMessageModelVersionSync(channel).send(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
