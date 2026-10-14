"""Mirror model version options id: reads
acme.modelregistry.v1.ModelVersionCalculationService/CompareModelVersionOptions and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.featurestore.v1 import feature_value_query_service_pb2 as featurestore_v1_feature_value_query_service_pb2
from acme.featurestore.v1 import (
    feature_value_query_service_pb2_grpc as featurestore_v1_feature_value_query_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_validation_service_pb2 as labeling_v1_label_set_validation_service_pb2
from acme.labeling.v1 import label_set_validation_service_pb2_grpc as labeling_v1_label_set_validation_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.modelregistry.v1 import (
    model_version_calculation_service_pb2 as modelregistry_v1_model_version_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_calculation_service_pb2_grpc as modelregistry_v1_model_version_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_lifecycle_service_pb2 as pipelines_v1_pipeline_run_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class MirrorModelVersionOptionsIdRecord:
    """What mirror_model_version_options_id keeps of each CompareModelVersionOptions response."""

    correlation_id: str
    model_version_id: str
    status: str


class MirrorModelVersionOptionsIdDestination(Protocol):
    """Where mirror_model_version_options_id hands each record."""

    async def apply(self, record: MirrorModelVersionOptionsIdRecord) -> None: ...


class MirrorModelVersionOptionsIdFeatureValueQuery:
    """Sends records to acme.featurestore.v1.FeatureValueQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_query_service_pb2_grpc.FeatureValueQueryServiceStub(channel)

    async def apply(self, record: MirrorModelVersionOptionsIdRecord) -> None:
        await self.stub.BrowseFeatureValues(
            featurestore_v1_feature_value_query_service_pb2.BrowseFeatureValuesRequest(
                filter=featurestore_v1_feature_value_query_service_pb2.BrowseFeatureValuesRequest.Filter(
                    region=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.model_version_id),
            ),
            timeout=30,
        )


class MirrorModelVersionOptionsIdPipelineRunLifecycle:
    """Passes records to acme.pipelines.v1.PipelineRunLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_lifecycle_service_pb2_grpc.PipelineRunLifecycleServiceStub(channel)

    async def apply(self, record: MirrorModelVersionOptionsIdRecord) -> None:
        await self.stub.ExpirePipelineRun(
            pipelines_v1_pipeline_run_lifecycle_service_pb2.ExpirePipelineRunRequest(
                reason=record.status,
                details=pipelines_v1_pipeline_run_lifecycle_service_pb2.ExpirePipelineRunRequest.Details(
                    reason_code=record.model_version_id,
                ),
                pipeline_run_id=record.correlation_id,
            ),
            timeout=30,
        )


class MirrorModelVersionOptionsIdLabelSetValidation:
    """Sends records to acme.labeling.v1.LabelSetValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_validation_service_pb2_grpc.LabelSetValidationServiceStub(channel)

    async def apply(self, record: MirrorModelVersionOptionsIdRecord) -> None:
        await self.stub.CheckLabelSetEligibility(
            labeling_v1_label_set_validation_service_pb2.CheckLabelSetEligibilityRequest(
                label_set=labeling_v1_labeling_pb2.LabelSet(parent_id=record.correlation_id),
                label_set_id=record.model_version_id,
            ),
            timeout=30,
        )


async def mirror_model_version_options_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionCalculationService/CompareModelVersionOptions and hands what it keeps
    to the sink of its kind.
    """
    source = modelregistry_v1_model_version_calculation_service_pb2_grpc.ModelVersionCalculationServiceStub(channel)
    reply = await source.CompareModelVersionOptions(
        modelregistry_v1_model_version_calculation_service_pb2.CompareModelVersionOptionsRequest(reason="main-mirror-model-version-options-id"),
        timeout=30,
    )
    record = MirrorModelVersionOptionsIdRecord(
        correlation_id=normalize(reply.result.correlation_id),
        model_version_id=reply.model_version.model_version_id,
        status=normalize(reply.result.status),
    )
    await act_on_mirror_model_version_options_id(channel, "feature-value-query", record)


async def act_on_mirror_model_version_options_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorModelVersionOptionsIdRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "feature-value-query": lambda: MirrorModelVersionOptionsIdFeatureValueQuery(channel).apply(record),
        "pipeline-run-lifecycle": lambda: MirrorModelVersionOptionsIdPipelineRunLifecycle(channel).apply(record),
        "label-set-validation": lambda: MirrorModelVersionOptionsIdLabelSetValidation(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
