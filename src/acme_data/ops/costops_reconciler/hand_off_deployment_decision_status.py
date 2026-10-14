"""Hand off deployment decision status: reads
acme.modelregistry.v1.DeploymentValidationService/ExplainDeploymentDecision and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomaly_approval_service_pb2 as anomalies_v1_anomaly_approval_service_pb2
from acme.anomalies.v1 import anomaly_approval_service_pb2_grpc as anomalies_v1_anomaly_approval_service_pb2_grpc
from acme.labeling.v1 import annotation_query_service_pb2 as labeling_v1_annotation_query_service_pb2
from acme.labeling.v1 import annotation_query_service_pb2_grpc as labeling_v1_annotation_query_service_pb2_grpc
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2 as modelregistry_v1_deployment_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2_grpc as modelregistry_v1_deployment_validation_service_pb2_grpc,
)
from acme.patients.v1 import patient_calculation_service_pb2 as patients_v1_patient_calculation_service_pb2
from acme.patients.v1 import patient_calculation_service_pb2_grpc as patients_v1_patient_calculation_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_approval_service_pb2 as recommendations_v1_recommendation_model_approval_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_approval_service_pb2_grpc as recommendations_v1_recommendation_model_approval_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HandOffDeploymentDecisionStatusRecord:
    """What hand_off_deployment_decision_status keeps of each ExplainDeploymentDecision response."""

    status: str
    outcome_status: str


class HandOffDeploymentDecisionStatusDestination(Protocol):
    """Where hand_off_deployment_decision_status hands each record."""

    async def deliver(self, record: HandOffDeploymentDecisionStatusRecord) -> None: ...


class HandOffDeploymentDecisionStatusAnomalyApproval:
    """Sends records to acme.anomalies.v1.AnomalyApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_approval_service_pb2_grpc.AnomalyApprovalServiceStub(channel)

    async def deliver(self, record: HandOffDeploymentDecisionStatusRecord) -> None:
        await self.stub.ListPendingAnomalies(
            anomalies_v1_anomaly_approval_service_pb2.ListPendingAnomaliesRequest(
                order_by=record.status,
            ),
            timeout=15,
        )


class HandOffDeploymentDecisionStatusAnnotationQuery:
    """Hands records to acme.labeling.v1.AnnotationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_query_service_pb2_grpc.AnnotationQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: HandOffDeploymentDecisionStatusRecord) -> None:
        await self.stub.SuggestAnnotations(
            labeling_v1_annotation_query_service_pb2.SuggestAnnotationsRequest(
                filter=labeling_v1_annotation_query_service_pb2.SuggestAnnotationsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=15,
        )


class HandOffDeploymentDecisionStatusRecommendationModelApproval:
    """Sends records to acme.recommendations.v1.RecommendationModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_approval_service_pb2_grpc.RecommendationModelApprovalServiceStub(
            channel,
        )

    async def deliver(self, record: HandOffDeploymentDecisionStatusRecord) -> None:
        await self.stub.EscalateRecommendationModel(
            recommendations_v1_recommendation_model_approval_service_pb2.EscalateRecommendationModelRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(
                    name=record.outcome_status,
                ),
                recommendation_model_id=record.status,
            ),
            timeout=15,
        )


class HandOffDeploymentDecisionStatusPatientCalculation:
    """Hands records to acme.patients.v1.PatientCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patients_v1_patient_calculation_service_pb2_grpc.PatientCalculationServiceStub(channel)

    async def deliver(self, record: HandOffDeploymentDecisionStatusRecord) -> None:
        await self.stub.ExplainPatientCalculation(
            patients_v1_patient_calculation_service_pb2.ExplainPatientCalculationRequest(
                reason=record.outcome_status,
            ),
            timeout=15,
        )


class HandOffDeploymentDecisionStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: HandOffDeploymentDecisionStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def hand_off_deployment_decision_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentValidationService/ExplainDeploymentDecision and hands what it keeps to
    the sink of its kind.
    """
    origin = modelregistry_v1_deployment_validation_service_pb2_grpc.DeploymentValidationServiceStub(channel)
    got = await origin.ExplainDeploymentDecision(
        modelregistry_v1_deployment_validation_service_pb2.ExplainDeploymentDecisionRequest(deployment_id="default-hand-off-deployment-decision-status"),
        timeout=15,
    )
    item = HandOffDeploymentDecisionStatusRecord(
        status=normalize(got.result.status),
        outcome_status=got.outcome.status,
    )
    await deliver_hand_off_deployment_decision_status(channel, "anomaly-approval", item)


async def deliver_hand_off_deployment_decision_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffDeploymentDecisionStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: HandOffDeploymentDecisionStatusDestination
    match kind:
        case "anomaly-approval":
            sink = HandOffDeploymentDecisionStatusAnomalyApproval(channel)
        case "annotation-query":
            sink = HandOffDeploymentDecisionStatusAnnotationQuery(channel)
        case "recommendation-model-approval":
            sink = HandOffDeploymentDecisionStatusRecommendationModelApproval(channel)
        case "patient-calculation":
            sink = HandOffDeploymentDecisionStatusPatientCalculation(channel)
        case _:
            sink = HandOffDeploymentDecisionStatusLogOnly()
    await sink.deliver(record)
