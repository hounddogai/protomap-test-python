"""Mirror anomaly feedback decision id: reads
acme.anomalies.v1.AnomalyFeedbackValidationService/ExplainAnomalyFeedbackDecision and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import (
    anomaly_feedback_validation_service_pb2 as anomalies_v1_anomaly_feedback_validation_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_validation_service_pb2_grpc as anomalies_v1_anomaly_feedback_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2 as modelregistry_v1_registered_model_sync_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_sync_service_pb2_grpc as modelregistry_v1_registered_model_sync_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2 as pipelines_v1_pipeline_lifecycle_service_pb2
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_lifecycle_service_pb2_grpc
from acme.secrets.v1 import secret_service_pb2 as secrets_v1_secret_service_pb2
from acme.secrets.v1 import secret_service_pb2_grpc as secrets_v1_secret_service_pb2_grpc
from acme.secrets.v1 import secrets_pb2 as secrets_v1_secrets_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorAnomalyFeedbackDecisionIdRecord:
    """What mirror_anomaly_feedback_decision_id keeps of each ExplainAnomalyFeedbackDecision response."""

    correlation_id: str
    kind: str
    message: str


class MirrorAnomalyFeedbackDecisionIdDestination(Protocol):
    """Where mirror_anomaly_feedback_decision_id hands each record."""

    async def apply(self, record: MirrorAnomalyFeedbackDecisionIdRecord) -> None: ...


class MirrorAnomalyFeedbackDecisionIdRegisteredModelSync:
    """Sends records to acme.modelregistry.v1.RegisteredModelSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_sync_service_pb2_grpc.RegisteredModelSyncServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorAnomalyFeedbackDecisionIdRecord) -> None:
        await self.stub.PullRegisteredModels(
            modelregistry_v1_registered_model_sync_service_pb2.PullRegisteredModelsRequest(
                details=modelregistry_v1_registered_model_sync_service_pb2.PullRegisteredModelsRequest.Details(
                    peer_region=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class MirrorAnomalyFeedbackDecisionIdPipelineLifecycle:
    """Hands records to acme.pipelines.v1.PipelineLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_lifecycle_service_pb2_grpc.PipelineLifecycleServiceStub(channel)

    async def apply(self, record: MirrorAnomalyFeedbackDecisionIdRecord) -> None:
        await self.stub.TerminatePipeline(
            pipelines_v1_pipeline_lifecycle_service_pb2.TerminatePipelineRequest(
                details=pipelines_v1_pipeline_lifecycle_service_pb2.TerminatePipelineRequest.Details(
                    reason_code=record.kind,
                ),
                reason=record.message,
            ),
            timeout=5,
        )


class MirrorAnomalyFeedbackDecisionIdSecret:
    """Passes records to acme.secrets.v1.SecretService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = secrets_v1_secret_service_pb2_grpc.SecretServiceStub(channel)

    @retry_transient
    async def apply(self, record: MirrorAnomalyFeedbackDecisionIdRecord) -> None:
        await self.stub.CloneSecret(
            secrets_v1_secret_service_pb2.CloneSecretRequest(
                request_id=record.message,
                secret=secrets_v1_secrets_pb2.Secret(currency_code=record.kind, secret_id=record.correlation_id),
            ),
            timeout=5,
        )


async def mirror_anomaly_feedback_decision_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.AnomalyFeedbackValidationService/ExplainAnomalyFeedbackDecision and hands what it
    keeps to the sink of its kind.
    """
    reader = anomalies_v1_anomaly_feedback_validation_service_pb2_grpc.AnomalyFeedbackValidationServiceStub(channel)
    found = await reader.ExplainAnomalyFeedbackDecision(
        anomalies_v1_anomaly_feedback_validation_service_pb2.ExplainAnomalyFeedbackDecisionRequest(reason="nightly-mirror-anomaly-feedback-decision-id"),
        timeout=5,
    )
    row = MirrorAnomalyFeedbackDecisionIdRecord(
        correlation_id=normalize(found.result.correlation_id),
        kind=found.anomaly_feedback.kind,
        message=found.result.message,
    )
    sinks: dict[str, MirrorAnomalyFeedbackDecisionIdDestination] = {
        "registered-model-sync": MirrorAnomalyFeedbackDecisionIdRegisteredModelSync(channel),
        "pipeline-lifecycle": MirrorAnomalyFeedbackDecisionIdPipelineLifecycle(channel),
        "secret": MirrorAnomalyFeedbackDecisionIdSecret(channel),
    }
    for kind, sink in sinks.items():
        if kind != "registered-model-sync":
            continue
        await sink.apply(row)
