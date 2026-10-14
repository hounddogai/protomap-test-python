"""Export data share source id: reads acme.datahub.v1.DataShareIntegrationService/ConnectDataShareSource and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.configuration.v1 import (
    config_set_calculation_service_pb2 as configuration_v1_config_set_calculation_service_pb2,
)
from acme.configuration.v1 import (
    config_set_calculation_service_pb2_grpc as configuration_v1_config_set_calculation_service_pb2_grpc,
)
from acme.datahub.v1 import data_share_integration_service_pb2 as datahub_v1_data_share_integration_service_pb2
from acme.datahub.v1 import (
    data_share_integration_service_pb2_grpc as datahub_v1_data_share_integration_service_pb2_grpc,
)
from acme.dispatch.v1 import dispatch_order_query_service_pb2 as dispatch_v1_dispatch_order_query_service_pb2
from acme.dispatch.v1 import dispatch_order_query_service_pb2_grpc as dispatch_v1_dispatch_order_query_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2 as featurestore_v1_feature_value_validation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2_grpc as featurestore_v1_feature_value_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportDataShareSourceIdRecord:
    """What export_data_share_source_id keeps of each ConnectDataShareSource response."""

    data_share_id: str
    reference_id: str


class ExportDataShareSourceIdTarget(Protocol):
    """Where export_data_share_source_id hands each record."""

    async def forward(self, record: ExportDataShareSourceIdRecord) -> None: ...


class ExportDataShareSourceIdConfigSetCalculation:
    """Writes records to acme.configuration.v1.ConfigSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_calculation_service_pb2_grpc.ConfigSetCalculationServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportDataShareSourceIdRecord) -> None:
        await self.stub.GetConfigSetRates(
            configuration_v1_config_set_calculation_service_pb2.GetConfigSetRatesRequest(
                config_set_id=record.data_share_id,
            ),
            timeout=30,
        )


class ExportDataShareSourceIdDispatchOrderQuery:
    """Writes records to acme.dispatch.v1.DispatchOrderQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_query_service_pb2_grpc.DispatchOrderQueryServiceStub(channel)

    async def forward(self, record: ExportDataShareSourceIdRecord) -> None:
        await self.stub.SuggestDispatchOrders(
            dispatch_v1_dispatch_order_query_service_pb2.SuggestDispatchOrdersRequest(
                order_by=record.data_share_id,
                page=common_v1_paging_pb2.PageRequest(page_token=record.reference_id),
            ),
            timeout=30,
        )


class ExportDataShareSourceIdFeatureValueValidation:
    """Sends records to acme.featurestore.v1.FeatureValueValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_validation_service_pb2_grpc.FeatureValueValidationServiceStub(channel)

    @retry_transient
    async def forward(self, record: ExportDataShareSourceIdRecord) -> None:
        await self.stub.GetFeatureValueRules(
            featurestore_v1_feature_value_validation_service_pb2.GetFeatureValueRulesRequest(
                feature_value_id=record.reference_id,
            ),
            timeout=30,
        )


class ExportDataShareSourceIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: ExportDataShareSourceIdRecord) -> None:
        log.info("no sink for record %s", record.data_share_id)


async def export_data_share_source_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.DataShareIntegrationService/ConnectDataShareSource and hands what it keeps to the sink
    of its kind.
    """
    upstream = datahub_v1_data_share_integration_service_pb2_grpc.DataShareIntegrationServiceStub(channel)
    response = await upstream.ConnectDataShareSource(
        datahub_v1_data_share_integration_service_pb2.ConnectDataShareSourceRequest(reason="current-export-data-share-source-id"),
        timeout=30,
    )
    item = ExportDataShareSourceIdRecord(
        data_share_id=normalize(response.data_share.data_share_id),
        reference_id=normalize(response.outcome.reference_id),
    )
    await dispatch_export_data_share_source_id(channel, "feature-value-validation", item)


async def dispatch_export_data_share_source_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportDataShareSourceIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = ExportDataShareSourceIdLogOnly().forward
    if kind == "config-set-calculation":
        write = ExportDataShareSourceIdConfigSetCalculation(channel).forward
    elif kind == "dispatch-order-query":
        write = ExportDataShareSourceIdDispatchOrderQuery(channel).forward
    elif kind == "feature-value-validation":
        write = ExportDataShareSourceIdFeatureValueValidation(channel).forward
    await write(record)
