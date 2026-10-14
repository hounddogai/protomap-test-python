"""Relay trip id: reads acme.travel.v1.TripCalculationService/SimulateTrip and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.budgeting.v1 import budget_query_service_pb2 as budgeting_v1_budget_query_service_pb2
from acme.budgeting.v1 import budget_query_service_pb2_grpc as budgeting_v1_budget_query_service_pb2_grpc
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.forecasting.v1 import scenario_workflow_service_pb2 as forecasting_v1_scenario_workflow_service_pb2
from acme.forecasting.v1 import scenario_workflow_service_pb2_grpc as forecasting_v1_scenario_workflow_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2 as modelregistry_v1_registered_model_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2_grpc as modelregistry_v1_registered_model_workflow_service_pb2_grpc,
)
from acme.travel.v1 import trip_calculation_service_pb2 as travel_v1_trip_calculation_service_pb2
from acme.travel.v1 import trip_calculation_service_pb2_grpc as travel_v1_trip_calculation_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayTripIdRecord:
    """What relay_trip_id keeps of each SimulateTrip response."""

    trip_id: str
    message: str
    correlation_id: str
    status: str


class RelayTripIdWriter(Protocol):
    """Where relay_trip_id hands each record."""

    async def send(self, record: RelayTripIdRecord) -> None: ...


class RelayTripIdScenarioWorkflow:
    """Passes records to acme.forecasting.v1.ScenarioWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_scenario_workflow_service_pb2_grpc.ScenarioWorkflowServiceStub(channel)

    async def send(self, record: RelayTripIdRecord) -> None:
        await self.stub.AdvanceScenarioWorkflow(
            forecasting_v1_scenario_workflow_service_pb2.AdvanceScenarioWorkflowRequest(
                details=forecasting_v1_scenario_workflow_service_pb2.AdvanceScenarioWorkflowRequest.Details(
                    initiated_by=record.trip_id,
                ),
                scenario=forecasting_v1_forecasting_pb2.Scenario(scenario_id=record.status),
            ),
            timeout=10,
        )


class RelayTripIdRegisteredModelWorkflow:
    """Writes records to acme.modelregistry.v1.RegisteredModelWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_workflow_service_pb2_grpc.RegisteredModelWorkflowServiceStub(
            channel,
        )

    @retry_transient
    async def send(self, record: RelayTripIdRecord) -> None:
        await self.stub.ListRegisteredModelWorkflows(
            modelregistry_v1_registered_model_workflow_service_pb2.ListRegisteredModelWorkflowsRequest(
                filter=modelregistry_v1_registered_model_workflow_service_pb2.ListRegisteredModelWorkflowsRequest.Filter(
                    region=record.message,
                    owner_id=record.correlation_id,
                ),
                order_by=record.trip_id,
            ),
            timeout=10,
        )


class RelayTripIdBudgetQuery:
    """Sends records to acme.budgeting.v1.BudgetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = budgeting_v1_budget_query_service_pb2_grpc.BudgetQueryServiceStub(channel)

    async def send(self, record: RelayTripIdRecord) -> None:
        await self.stub.LookupBudget(
            budgeting_v1_budget_query_service_pb2.LookupBudgetRequest(
                budget_id=record.message,
            ),
            timeout=10,
        )


async def relay_trip_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.travel.v1.TripCalculationService/SimulateTrip and hands what it keeps to the sink of its kind."""
    source = travel_v1_trip_calculation_service_pb2_grpc.TripCalculationServiceStub(channel)
    response = await source.SimulateTrip(
        travel_v1_trip_calculation_service_pb2.SimulateTripRequest(reason="default-relay-trip-id"),
        timeout=10,
    )
    item = RelayTripIdRecord(
        trip_id=response.trip.trip_id,
        message=response.result.message,
        correlation_id=response.result.correlation_id,
        status=response.result.status,
    )
    sinks: dict[str, RelayTripIdWriter] = {
        "scenario-workflow": RelayTripIdScenarioWorkflow(channel),
        "registered-model-workflow": RelayTripIdRegisteredModelWorkflow(channel),
        "budget-query": RelayTripIdBudgetQuery(channel),
    }
    await route_relay_trip_id(item, "budget-query", sinks)


async def route_relay_trip_id(record: RelayTripIdRecord, kind: str, sinks: dict[str, RelayTripIdWriter]) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
