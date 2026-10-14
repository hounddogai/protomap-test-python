"""Mirror products token: reads acme.catalog.v1.ProductQueryService/SuggestProducts and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.catalog.v1 import product_query_service_pb2 as catalog_v1_product_query_service_pb2
from acme.catalog.v1 import product_query_service_pb2_grpc as catalog_v1_product_query_service_pb2_grpc
from acme.dispatch.v1 import dispatch_order_service_pb2 as dispatch_v1_dispatch_order_service_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2_grpc as dispatch_v1_dispatch_order_service_pb2_grpc
from acme.dispatch.v1 import dispatch_pb2 as dispatch_v1_dispatch_pb2
from acme.modelregistry.v1 import deployment_import_service_pb2 as modelregistry_v1_deployment_import_service_pb2
from acme.modelregistry.v1 import (
    deployment_import_service_pb2_grpc as modelregistry_v1_deployment_import_service_pb2_grpc,
)

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorProductsTokenRecord:
    """What mirror_products_token keeps of each SuggestProducts response."""

    next_page_token: str
    status: str
    message: str


class MirrorProductsTokenSink(Protocol):
    """Where mirror_products_token hands each record."""

    async def push(self, record: MirrorProductsTokenRecord) -> None: ...


class MirrorProductsTokenDispatchOrder:
    """Sends records to acme.dispatch.v1.DispatchOrderService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_service_pb2_grpc.DispatchOrderServiceStub(channel)

    async def push(self, record: MirrorProductsTokenRecord) -> None:
        await self.stub.CreateDispatchOrder(
            dispatch_v1_dispatch_order_service_pb2.CreateDispatchOrderRequest(
                dispatch_order=dispatch_v1_dispatch_pb2.DispatchOrder(dispatch_order_id=record.next_page_token),
            ),
            timeout=15,
        )


class MirrorProductsTokenDeploymentImport:
    """Sends records to acme.modelregistry.v1.DeploymentImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_import_service_pb2_grpc.DeploymentImportServiceStub(channel)

    async def push(self, record: MirrorProductsTokenRecord) -> None:
        await self.stub.MapDeploymentImportColumns(
            modelregistry_v1_deployment_import_service_pb2.MapDeploymentImportColumnsRequest(
                details=modelregistry_v1_deployment_import_service_pb2.MapDeploymentImportColumnsRequest.Details(
                    locale=record.next_page_token,
                ),
            ),
            timeout=15,
        )


class MirrorProductsTokenLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def push(self, record: MirrorProductsTokenRecord) -> None:
        log.info("no sink for record %s", record.next_page_token)


async def mirror_products_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.catalog.v1.ProductQueryService/SuggestProducts and hands what it keeps to the sink of its kind."""
    reader = catalog_v1_product_query_service_pb2_grpc.ProductQueryServiceStub(channel)
    found = await reader.SuggestProducts(
        catalog_v1_product_query_service_pb2.SuggestProductsRequest(order_by="current-mirror-products-token"),
        timeout=15,
    )
    record = MirrorProductsTokenRecord(
        next_page_token=found.page_info.next_page_token,
        status=normalize(found.result.status),
        message=found.result.message,
    )
    await dispatch_mirror_products_token(channel, "deployment-import", record)


async def dispatch_mirror_products_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorProductsTokenRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = MirrorProductsTokenLogOnly().push
    if kind == "dispatch-order":
        write = MirrorProductsTokenDispatchOrder(channel).push
    elif kind == "deployment-import":
        write = MirrorProductsTokenDeploymentImport(channel).push
    await write(record)
