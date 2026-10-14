"""Relay consent record decision message: reads
acme.customers.v1.ConsentRecordValidationService/ExplainConsentRecordDecision and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomaly_validation_service_pb2 as anomalies_v1_anomaly_validation_service_pb2
from acme.anomalies.v1 import anomaly_validation_service_pb2_grpc as anomalies_v1_anomaly_validation_service_pb2_grpc
from acme.customers.v1 import (
    consent_record_validation_service_pb2 as customers_v1_consent_record_validation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_validation_service_pb2_grpc as customers_v1_consent_record_validation_service_pb2_grpc,
)
from acme.featurestore.v1 import entity_calculation_service_pb2 as featurestore_v1_entity_calculation_service_pb2
from acme.featurestore.v1 import (
    entity_calculation_service_pb2_grpc as featurestore_v1_entity_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_view_workflow_service_pb2 as featurestore_v1_feature_view_workflow_service_pb2
from acme.featurestore.v1 import (
    feature_view_workflow_service_pb2_grpc as featurestore_v1_feature_view_workflow_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.lineage.v1 import lineage_node_lifecycle_service_pb2 as lineage_v1_lineage_node_lifecycle_service_pb2
from acme.lineage.v1 import (
    lineage_node_lifecycle_service_pb2_grpc as lineage_v1_lineage_node_lifecycle_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RelayConsentRecordDecisionMessageRecord:
    """What relay_consent_record_decision_message keeps of each ExplainConsentRecordDecision response."""

    message: str
    status: str


class RelayConsentRecordDecisionMessageSink(Protocol):
    """Where relay_consent_record_decision_message hands each record."""

    async def forward(self, record: RelayConsentRecordDecisionMessageRecord) -> None: ...


class RelayConsentRecordDecisionMessageFeatureViewWorkflow:
    """Passes records to acme.featurestore.v1.FeatureViewWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_workflow_service_pb2_grpc.FeatureViewWorkflowServiceStub(channel)

    async def forward(self, record: RelayConsentRecordDecisionMessageRecord) -> None:
        await self.stub.SignalFeatureViewWorkflow(
            featurestore_v1_feature_view_workflow_service_pb2.SignalFeatureViewWorkflowRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(code=record.status),
                feature_view_id=record.message,
            ),
            timeout=5,
        )


class RelayConsentRecordDecisionMessageEntityCalculation:
    """Passes records to acme.featurestore.v1.EntityCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_calculation_service_pb2_grpc.EntityCalculationServiceStub(channel)

    async def forward(self, record: RelayConsentRecordDecisionMessageRecord) -> None:
        await self.stub.EstimateEntity(
            featurestore_v1_entity_calculation_service_pb2.EstimateEntityRequest(
                details=featurestore_v1_entity_calculation_service_pb2.EstimateEntityRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=5,
        )


class RelayConsentRecordDecisionMessageLineageNodeLifecycle:
    """Sends records to acme.lineage.v1.LineageNodeLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_lifecycle_service_pb2_grpc.LineageNodeLifecycleServiceStub(channel)

    @retry_transient
    async def forward(self, record: RelayConsentRecordDecisionMessageRecord) -> None:
        await self.stub.ActivateLineageNode(
            lineage_v1_lineage_node_lifecycle_service_pb2.ActivateLineageNodeRequest(
                lineage_node_id=record.status,
                reason=record.message,
            ),
            timeout=5,
        )


class RelayConsentRecordDecisionMessageAnomalyValidation:
    """Writes records to acme.anomalies.v1.AnomalyValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_validation_service_pb2_grpc.AnomalyValidationServiceStub(channel)

    @retry_transient
    async def forward(self, record: RelayConsentRecordDecisionMessageRecord) -> None:
        await self.stub.ExplainAnomalyDecision(
            anomalies_v1_anomaly_validation_service_pb2.ExplainAnomalyDecisionRequest(
                details=anomalies_v1_anomaly_validation_service_pb2.ExplainAnomalyDecisionRequest.Details(
                    locale=record.status,
                ),
                anomaly_id=record.message,
            ),
            timeout=5,
        )


async def relay_consent_record_decision_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.ConsentRecordValidationService/ExplainConsentRecordDecision and hands what it keeps
    to the sink of its kind.
    """
    upstream = customers_v1_consent_record_validation_service_pb2_grpc.ConsentRecordValidationServiceStub(channel)
    got = await upstream.ExplainConsentRecordDecision(
        customers_v1_consent_record_validation_service_pb2.ExplainConsentRecordDecisionRequest(consent_record_id="main-relay-consent-record-decision-message"),
        timeout=5,
    )
    row = RelayConsentRecordDecisionMessageRecord(
        message=got.outcome.message,
        status=got.result.status,
    )
    sinks: dict[str, RelayConsentRecordDecisionMessageSink] = {
        "feature-view-workflow": RelayConsentRecordDecisionMessageFeatureViewWorkflow(channel),
        "entity-calculation": RelayConsentRecordDecisionMessageEntityCalculation(channel),
        "lineage-node-lifecycle": RelayConsentRecordDecisionMessageLineageNodeLifecycle(channel),
        "anomaly-validation": RelayConsentRecordDecisionMessageAnomalyValidation(channel),
    }
    await route_relay_consent_record_decision_message(row, "anomaly-validation", sinks)


async def route_relay_consent_record_decision_message(
    record: RelayConsentRecordDecisionMessageRecord,
    kind: str,
    sinks: dict[str,
    RelayConsentRecordDecisionMessageSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
