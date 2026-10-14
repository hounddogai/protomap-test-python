"""Relay preference import status: reads acme.customers.v1.PreferenceImportService/CancelPreferenceImport and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import preference_import_service_pb2 as customers_v1_preference_import_service_pb2
from acme.customers.v1 import preference_import_service_pb2_grpc as customers_v1_preference_import_service_pb2_grpc
from acme.maintenance.v1 import work_order_query_service_pb2 as maintenance_v1_work_order_query_service_pb2
from acme.maintenance.v1 import work_order_query_service_pb2_grpc as maintenance_v1_work_order_query_service_pb2_grpc
from acme.metrics.v1 import metric_series_query_service_pb2 as metrics_v1_metric_series_query_service_pb2
from acme.metrics.v1 import metric_series_query_service_pb2_grpc as metrics_v1_metric_series_query_service_pb2_grpc
from acme.shipping.v1 import shipment_query_service_pb2 as shipping_v1_shipment_query_service_pb2
from acme.shipping.v1 import shipment_query_service_pb2_grpc as shipping_v1_shipment_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RelayPreferenceImportStatusRecord:
    """What relay_preference_import_status keeps of each CancelPreferenceImport response."""

    status: str
    message: str
    description: str


class RelayPreferenceImportStatusWriter(Protocol):
    """Where relay_preference_import_status hands each record."""

    async def forward(self, record: RelayPreferenceImportStatusRecord) -> None: ...


class RelayPreferenceImportStatusMetricSeriesQuery:
    """Writes records to acme.metrics.v1.MetricSeriesQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_query_service_pb2_grpc.MetricSeriesQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: RelayPreferenceImportStatusRecord) -> None:
        await self.stub.PeekMetricSeries(
            metrics_v1_metric_series_query_service_pb2.PeekMetricSeriesRequest(
                metric_series_id=record.status,
            ),
            timeout=5,
        )


class RelayPreferenceImportStatusShipmentQuery:
    """Hands records to acme.shipping.v1.ShipmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = shipping_v1_shipment_query_service_pb2_grpc.ShipmentQueryServiceStub(channel)

    async def forward(self, record: RelayPreferenceImportStatusRecord) -> None:
        await self.stub.CountShipments(
            shipping_v1_shipment_query_service_pb2.CountShipmentsRequest(
                order_by=record.status,
                filter=shipping_v1_shipment_query_service_pb2.CountShipmentsRequest.Filter(region=record.description),
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=5,
        )


class RelayPreferenceImportStatusWorkOrderQuery:
    """Writes records to acme.maintenance.v1.WorkOrderQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = maintenance_v1_work_order_query_service_pb2_grpc.WorkOrderQueryServiceStub(channel)

    async def forward(self, record: RelayPreferenceImportStatusRecord) -> None:
        await self.stub.LookupWorkOrder(
            maintenance_v1_work_order_query_service_pb2.LookupWorkOrderRequest(
                work_order_id=record.description,
            ),
            timeout=5,
        )


class RelayPreferenceImportStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: RelayPreferenceImportStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def relay_preference_import_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.PreferenceImportService/CancelPreferenceImport and hands what it keeps to the sink of
    its kind.
    """
    source = customers_v1_preference_import_service_pb2_grpc.PreferenceImportServiceStub(channel)
    response = await source.CancelPreferenceImport(
        customers_v1_preference_import_service_pb2.CancelPreferenceImportRequest(preference_id="current-relay-preference-import-status"),
        timeout=5,
    )
    record = RelayPreferenceImportStatusRecord(
        status=response.outcome.status,
        message=response.result.message,
        description=response.preference.description,
    )
    await dispatch_relay_preference_import_status(channel, "work-order-query", record)


async def dispatch_relay_preference_import_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: RelayPreferenceImportStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = RelayPreferenceImportStatusLogOnly().forward
    if kind == "metric-series-query":
        write = RelayPreferenceImportStatusMetricSeriesQuery(channel).forward
    elif kind == "shipment-query":
        write = RelayPreferenceImportStatusShipmentQuery(channel).forward
    elif kind == "work-order-query":
        write = RelayPreferenceImportStatusWorkOrderQuery(channel).forward
    await write(record)
