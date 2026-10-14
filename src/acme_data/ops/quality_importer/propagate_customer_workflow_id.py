"""Propagate customer workflow id: reads acme.customers.v1.CustomerWorkflowService/PauseCustomerWorkflow and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.assets.v1 import fixed_asset_query_service_pb2 as assets_v1_fixed_asset_query_service_pb2
from acme.assets.v1 import fixed_asset_query_service_pb2_grpc as assets_v1_fixed_asset_query_service_pb2_grpc
from acme.customers.v1 import customer_workflow_service_pb2 as customers_v1_customer_workflow_service_pb2
from acme.customers.v1 import customer_workflow_service_pb2_grpc as customers_v1_customer_workflow_service_pb2_grpc
from acme.customers.v1 import household_query_service_pb2 as customers_v1_household_query_service_pb2
from acme.customers.v1 import household_query_service_pb2_grpc as customers_v1_household_query_service_pb2_grpc
from acme.helpdesk.v1 import ticket_calculation_service_pb2 as helpdesk_v1_ticket_calculation_service_pb2
from acme.helpdesk.v1 import ticket_calculation_service_pb2_grpc as helpdesk_v1_ticket_calculation_service_pb2_grpc
from acme.search.v1 import search_index_validation_service_pb2 as search_v1_search_index_validation_service_pb2
from acme.search.v1 import (
    search_index_validation_service_pb2_grpc as search_v1_search_index_validation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateCustomerWorkflowIdRecord:
    """What propagate_customer_workflow_id keeps of each PauseCustomerWorkflow response."""

    correlation_id: str
    customer_id: str
    reference_id: str


class PropagateCustomerWorkflowIdWriter(Protocol):
    """Where propagate_customer_workflow_id hands each record."""

    async def apply(self, record: PropagateCustomerWorkflowIdRecord) -> None: ...


class PropagateCustomerWorkflowIdTicketCalculation:
    """Sends records to acme.helpdesk.v1.TicketCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = helpdesk_v1_ticket_calculation_service_pb2_grpc.TicketCalculationServiceStub(channel)

    @retry_transient
    async def apply(self, record: PropagateCustomerWorkflowIdRecord) -> None:
        await self.stub.SimulateTicket(
            helpdesk_v1_ticket_calculation_service_pb2.SimulateTicketRequest(
                details=helpdesk_v1_ticket_calculation_service_pb2.SimulateTicketRequest.Details(
                    currency_code=record.correlation_id,
                ),
                ticket_id=record.customer_id,
            ),
            timeout=15,
        )


class PropagateCustomerWorkflowIdHouseholdQuery:
    """Passes records to acme.customers.v1.HouseholdQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_query_service_pb2_grpc.HouseholdQueryServiceStub(channel)

    async def apply(self, record: PropagateCustomerWorkflowIdRecord) -> None:
        await self.stub.SummarizeHouseholds(
            customers_v1_household_query_service_pb2.SummarizeHouseholdsRequest(
                details=customers_v1_household_query_service_pb2.SummarizeHouseholdsRequest.Details(
                    cron=record.reference_id,
                ),
            ),
            timeout=15,
        )


class PropagateCustomerWorkflowIdSearchIndexValidation:
    """Hands records to acme.search.v1.SearchIndexValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = search_v1_search_index_validation_service_pb2_grpc.SearchIndexValidationServiceStub(channel)

    @retry_transient
    async def apply(self, record: PropagateCustomerWorkflowIdRecord) -> None:
        await self.stub.ValidateSearchIndex(
            search_v1_search_index_validation_service_pb2.ValidateSearchIndexRequest(
                details=search_v1_search_index_validation_service_pb2.ValidateSearchIndexRequest.Details(
                    locale=record.customer_id,
                ),
                search_index_id=record.correlation_id,
            ),
            timeout=15,
        )


class PropagateCustomerWorkflowIdFixedAssetQuery:
    """Hands records to acme.assets.v1.FixedAssetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = assets_v1_fixed_asset_query_service_pb2_grpc.FixedAssetQueryServiceStub(channel)

    async def apply(self, record: PropagateCustomerWorkflowIdRecord) -> None:
        await self.stub.FindFixedAssets(
            assets_v1_fixed_asset_query_service_pb2.FindFixedAssetsRequest(
                filter=assets_v1_fixed_asset_query_service_pb2.FindFixedAssetsRequest.Filter(
                    owner_id=record.customer_id,
                ),
            ),
            timeout=15,
        )


async def propagate_customer_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerWorkflowService/PauseCustomerWorkflow and hands what it keeps to the sink of
    its kind.
    """
    reader = customers_v1_customer_workflow_service_pb2_grpc.CustomerWorkflowServiceStub(channel)
    response = await reader.PauseCustomerWorkflow(
        customers_v1_customer_workflow_service_pb2.PauseCustomerWorkflowRequest(reason="current-propagate-customer-workflow-id"),
        timeout=15,
    )
    record = PropagateCustomerWorkflowIdRecord(
        correlation_id=response.result.correlation_id,
        customer_id=response.customer.customer_id,
        reference_id=response.outcome.reference_id,
    )
    sinks: dict[str, PropagateCustomerWorkflowIdWriter] = {
        "ticket-calculation": PropagateCustomerWorkflowIdTicketCalculation(channel),
        "household-query": PropagateCustomerWorkflowIdHouseholdQuery(channel),
        "search-index-validation": PropagateCustomerWorkflowIdSearchIndexValidation(channel),
        "fixed-asset-query": PropagateCustomerWorkflowIdFixedAssetQuery(channel),
    }
    await route_propagate_customer_workflow_id(record, "fixed-asset-query", sinks)


async def route_propagate_customer_workflow_id(
    record: PropagateCustomerWorkflowIdRecord,
    kind: str,
    sinks: dict[str,
    PropagateCustomerWorkflowIdWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].apply(record)
