"""Relay registered models message: reads acme.modelregistry.v1.RegisteredModelQueryService/FindRegisteredModels and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.checkout.v1 import checkout_session_query_service_pb2 as checkout_v1_checkout_session_query_service_pb2
from acme.checkout.v1 import (
    checkout_session_query_service_pb2_grpc as checkout_v1_checkout_session_query_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_reporting_service_pb2 as lineage_v1_lineage_node_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_node_reporting_service_pb2_grpc as lineage_v1_lineage_node_reporting_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_query_service_pb2 as modelregistry_v1_registered_model_query_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_query_service_pb2_grpc as modelregistry_v1_registered_model_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayRegisteredModelsMessageRecord:
    """What relay_registered_models_message keeps of each FindRegisteredModels response."""

    message: str
    status: str


class RelayRegisteredModelsMessageTarget(Protocol):
    """Where relay_registered_models_message hands each record."""

    async def send(self, record: RelayRegisteredModelsMessageRecord) -> None: ...


class RelayRegisteredModelsMessageCheckoutSessionQuery:
    """Passes records to acme.checkout.v1.CheckoutSessionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = checkout_v1_checkout_session_query_service_pb2_grpc.CheckoutSessionQueryServiceStub(channel)

    async def send(self, record: RelayRegisteredModelsMessageRecord) -> None:
        await self.stub.LookupCheckoutSession(
            checkout_v1_checkout_session_query_service_pb2.LookupCheckoutSessionRequest(
                checkout_session_id=record.message,
            ),
            timeout=10,
        )


class RelayRegisteredModelsMessageLineageNodeReporting:
    """Hands records to acme.lineage.v1.LineageNodeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_reporting_service_pb2_grpc.LineageNodeReportingServiceStub(channel)

    async def send(self, record: RelayRegisteredModelsMessageRecord) -> None:
        await self.stub.ShareLineageNodeReport(
            lineage_v1_lineage_node_reporting_service_pb2.ShareLineageNodeReportRequest(
                reason=record.status,
                details=lineage_v1_lineage_node_reporting_service_pb2.ShareLineageNodeReportRequest.Details(
                    template_id=record.message,
                ),
            ),
            timeout=10,
        )


async def relay_registered_models_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelQueryService/FindRegisteredModels and hands what it keeps to the
    sink of its kind.
    """
    origin = modelregistry_v1_registered_model_query_service_pb2_grpc.RegisteredModelQueryServiceStub(channel)
    got = await origin.FindRegisteredModels(
        modelregistry_v1_registered_model_query_service_pb2.FindRegisteredModelsRequest(order_by="primary-relay-registered-models-message"),
        timeout=10,
    )
    row = RelayRegisteredModelsMessageRecord(
        message=got.result.message,
        status=normalize(got.result.status),
    )
    sinks: dict[str, RelayRegisteredModelsMessageTarget] = {
        "checkout-session-query": RelayRegisteredModelsMessageCheckoutSessionQuery(channel),
        "lineage-node-reporting": RelayRegisteredModelsMessageLineageNodeReporting(channel),
    }
    for kind, sink in sinks.items():
        if kind != "checkout-session-query":
            continue
        await sink.send(row)
