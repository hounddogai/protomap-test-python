"""Relay driver homes message: reads acme.driverapp.v1.DriverHomeQueryService/BrowseDriverHomes and hands what it
keeps to acme.configuration.v1.ConfigSetService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.configuration.v1 import config_set_service_pb2 as configuration_v1_config_set_service_pb2
from acme.configuration.v1 import config_set_service_pb2_grpc as configuration_v1_config_set_service_pb2_grpc
from acme.driverapp.v1 import driver_home_query_service_pb2 as driverapp_v1_driver_home_query_service_pb2
from acme.driverapp.v1 import driver_home_query_service_pb2_grpc as driverapp_v1_driver_home_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayDriverHomesMessageRecord:
    """What relay_driver_homes_message keeps of each BrowseDriverHomes response."""

    message: str
    correlation_id: str
    status: str


class RelayDriverHomesMessageConfigSet:
    """Passes records to acme.configuration.v1.ConfigSetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_service_pb2_grpc.ConfigSetServiceStub(channel)

    async def forward(self, record: RelayDriverHomesMessageRecord) -> None:
        await self.stub.SearchConfigSets(
            configuration_v1_config_set_service_pb2.SearchConfigSetsRequest(
                filter=configuration_v1_config_set_service_pb2.SearchConfigSetsRequest.Filter(region=record.message),
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
            ),
            timeout=5,
        )


async def relay_driver_homes_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.driverapp.v1.DriverHomeQueryService/BrowseDriverHomes and hands what it keeps to
    acme.configuration.v1.ConfigSetService.
    """
    reader = driverapp_v1_driver_home_query_service_pb2_grpc.DriverHomeQueryServiceStub(channel)
    found = await reader.BrowseDriverHomes(
        driverapp_v1_driver_home_query_service_pb2.BrowseDriverHomesRequest(order_by="main-relay-driver-homes-message"),
        timeout=5,
    )
    item = RelayDriverHomesMessageRecord(
        message=found.result.message,
        correlation_id=normalize(found.result.correlation_id),
        status=found.result.status,
    )
    await RelayDriverHomesMessageConfigSet(channel).forward(item)
