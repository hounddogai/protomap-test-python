"""Route scenario id: reads acme.forecasting.v1.ScenarioCalculationService/QuoteScenario and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2 as featurestore_v1_feature_value_workflow_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_workflow_service_pb2_grpc as featurestore_v1_feature_value_workflow_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_view_approval_service_pb2 as featurestore_v1_feature_view_approval_service_pb2
from acme.featurestore.v1 import (
    feature_view_approval_service_pb2_grpc as featurestore_v1_feature_view_approval_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.forecasting.v1 import scenario_calculation_service_pb2 as forecasting_v1_scenario_calculation_service_pb2
from acme.forecasting.v1 import (
    scenario_calculation_service_pb2_grpc as forecasting_v1_scenario_calculation_service_pb2_grpc,
)


@dataclass(frozen=True)
class RouteScenarioIdRecord:
    """What route_scenario_id keeps of each QuoteScenario response."""

    correlation_id: str
    status: str
    scenario_id: str


class RouteScenarioIdDestination(Protocol):
    """Where route_scenario_id hands each record."""

    async def write(self, record: RouteScenarioIdRecord) -> None: ...


class RouteScenarioIdFeatureViewApproval:
    """Hands records to acme.featurestore.v1.FeatureViewApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_approval_service_pb2_grpc.FeatureViewApprovalServiceStub(channel)

    async def write(self, record: RouteScenarioIdRecord) -> None:
        await self.stub.DelegateFeatureViewApproval(
            featurestore_v1_feature_view_approval_service_pb2.DelegateFeatureViewApprovalRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(feature_view_id=record.scenario_id),
                feature_view_id=record.status,
            ),
            timeout=30,
        )


class RouteScenarioIdFeatureValueWorkflow:
    """Hands records to acme.featurestore.v1.FeatureValueWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_workflow_service_pb2_grpc.FeatureValueWorkflowServiceStub(channel)

    async def write(self, record: RouteScenarioIdRecord) -> None:
        await self.stub.InspectFeatureValueWorkflow(
            featurestore_v1_feature_value_workflow_service_pb2.InspectFeatureValueWorkflowRequest(
                feature_value_id=record.correlation_id,
            ),
            timeout=30,
        )


async def route_scenario_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ScenarioCalculationService/QuoteScenario and hands what it keeps to the sink of its
    kind.
    """
    origin = forecasting_v1_scenario_calculation_service_pb2_grpc.ScenarioCalculationServiceStub(channel)
    reply = await origin.QuoteScenario(
        forecasting_v1_scenario_calculation_service_pb2.QuoteScenarioRequest(scenario_id="default-route-scenario-id"),
        timeout=30,
    )
    record = RouteScenarioIdRecord(
        correlation_id=reply.result.correlation_id,
        status=reply.result.status,
        scenario_id=reply.scenario.scenario_id,
    )
    sinks: dict[str, RouteScenarioIdDestination] = {
        "feature-view-approval": RouteScenarioIdFeatureViewApproval(channel),
        "feature-value-workflow": RouteScenarioIdFeatureValueWorkflow(channel),
    }
    await route_route_scenario_id(record, "feature-view-approval", sinks)


async def route_route_scenario_id(
    record: RouteScenarioIdRecord,
    kind: str,
    sinks: dict[str,
    RouteScenarioIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].write(record)
