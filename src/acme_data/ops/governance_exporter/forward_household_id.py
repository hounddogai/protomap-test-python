"""Forward household id: reads acme.customers.v1.HouseholdValidationService/ValidateHousehold and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_sync_service_pb2 as customers_v1_consent_record_sync_service_pb2
from acme.customers.v1 import consent_record_sync_service_pb2_grpc as customers_v1_consent_record_sync_service_pb2_grpc
from acme.customers.v1 import household_validation_service_pb2 as customers_v1_household_validation_service_pb2
from acme.customers.v1 import (
    household_validation_service_pb2_grpc as customers_v1_household_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import scenario_validation_service_pb2 as forecasting_v1_scenario_validation_service_pb2
from acme.forecasting.v1 import (
    scenario_validation_service_pb2_grpc as forecasting_v1_scenario_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2 as modelregistry_v1_registered_model_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2_grpc as modelregistry_v1_registered_model_lifecycle_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2 as recommendations_v1_recommendation_model_validation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2_grpc as recommendations_v1_recommendation_model_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2


@dataclass(frozen=True)
class ForwardHouseholdIdRecord:
    """What forward_household_id keeps of each ValidateHousehold response."""

    correlation_id: str
    status: str
    message: str


class ForwardHouseholdIdWriter(Protocol):
    """Where forward_household_id hands each record."""

    async def push(self, record: ForwardHouseholdIdRecord) -> None: ...


class ForwardHouseholdIdScenarioValidation:
    """Passes records to acme.forecasting.v1.ScenarioValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_scenario_validation_service_pb2_grpc.ScenarioValidationServiceStub(channel)

    async def push(self, record: ForwardHouseholdIdRecord) -> None:
        await self.stub.GetScenarioRules(
            forecasting_v1_scenario_validation_service_pb2.GetScenarioRulesRequest(
                scenario_id=record.correlation_id,
            ),
            timeout=15,
        )


class ForwardHouseholdIdRegisteredModelLifecycle:
    """Hands records to acme.modelregistry.v1.RegisteredModelLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_lifecycle_service_pb2_grpc.RegisteredModelLifecycleServiceStub(
            channel,
        )

    async def push(self, record: ForwardHouseholdIdRecord) -> None:
        await self.stub.TerminateRegisteredModel(
            modelregistry_v1_registered_model_lifecycle_service_pb2.TerminateRegisteredModelRequest(
                registered_model_id=record.message,
                reason=record.status,
                details=modelregistry_v1_registered_model_lifecycle_service_pb2.TerminateRegisteredModelRequest.Details(
                    reason_code=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class ForwardHouseholdIdConsentRecordSync:
    """Passes records to acme.customers.v1.ConsentRecordSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_sync_service_pb2_grpc.ConsentRecordSyncServiceStub(channel)

    async def push(self, record: ForwardHouseholdIdRecord) -> None:
        await self.stub.ReconcileConsentRecords(
            customers_v1_consent_record_sync_service_pb2.ReconcileConsentRecordsRequest(
                details=customers_v1_consent_record_sync_service_pb2.ReconcileConsentRecordsRequest.Details(
                    resolution=record.correlation_id,
                ),
            ),
            timeout=15,
        )


class ForwardHouseholdIdRecommendationModelValidation:
    """Writes records to acme.recommendations.v1.RecommendationModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_validation_service_pb2_grpc.RecommendationModelValidationServiceStub(
            channel,
        )

    async def push(self, record: ForwardHouseholdIdRecord) -> None:
        await self.stub.NormalizeRecommendationModel(
            recommendations_v1_recommendation_model_validation_service_pb2.NormalizeRecommendationModelRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(
                    recommendation_model_id=record.correlation_id,
                    name=record.status,
                ),
                recommendation_model_id=record.message,
            ),
            timeout=15,
        )


async def forward_household_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.HouseholdValidationService/ValidateHousehold and hands what it keeps to the sink of
    its kind.
    """
    source = customers_v1_household_validation_service_pb2_grpc.HouseholdValidationServiceStub(channel)
    found = await source.ValidateHousehold(
        customers_v1_household_validation_service_pb2.ValidateHouseholdRequest(reason="main-forward-household-id"),
        timeout=15,
    )
    row = ForwardHouseholdIdRecord(
        correlation_id=found.result.correlation_id,
        status=found.result.status,
        message=found.result.message,
    )
    sinks: dict[str, ForwardHouseholdIdWriter] = {
        "scenario-validation": ForwardHouseholdIdScenarioValidation(channel),
        "registered-model-lifecycle": ForwardHouseholdIdRegisteredModelLifecycle(channel),
        "consent-record-sync": ForwardHouseholdIdConsentRecordSync(channel),
        "recommendation-model-validation": ForwardHouseholdIdRecommendationModelValidation(channel),
    }
    await route_forward_household_id(row, "consent-record-sync", sinks)


async def route_forward_household_id(
    record: ForwardHouseholdIdRecord,
    kind: str,
    sinks: dict[str,
    ForwardHouseholdIdWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].push(record)
