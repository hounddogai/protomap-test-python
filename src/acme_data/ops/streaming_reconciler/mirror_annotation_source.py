"""Mirror annotation source: reads acme.labeling.v1.AnnotationValidationService/ScoreAnnotation and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_query_service_pb2 as admissions_v1_admission_query_service_pb2
from acme.admissions.v1 import admission_query_service_pb2_grpc as admissions_v1_admission_query_service_pb2_grpc
from acme.configuration.v1 import config_set_query_service_pb2 as configuration_v1_config_set_query_service_pb2
from acme.configuration.v1 import (
    config_set_query_service_pb2_grpc as configuration_v1_config_set_query_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_validation_service_pb2 as labeling_v1_annotation_validation_service_pb2
from acme.labeling.v1 import (
    annotation_validation_service_pb2_grpc as labeling_v1_annotation_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import deployment_lifecycle_service_pb2 as modelregistry_v1_deployment_lifecycle_service_pb2
from acme.modelregistry.v1 import (
    deployment_lifecycle_service_pb2_grpc as modelregistry_v1_deployment_lifecycle_service_pb2_grpc,
)


@dataclass(frozen=True)
class MirrorAnnotationSourceRecord:
    """What mirror_annotation_source keeps of each ScoreAnnotation response."""

    source: str
    correlation_id: str


class MirrorAnnotationSourceDestination(Protocol):
    """Where mirror_annotation_source hands each record."""

    async def deliver(self, record: MirrorAnnotationSourceRecord) -> None: ...


class MirrorAnnotationSourceAdmissionQuery:
    """Hands records to acme.admissions.v1.AdmissionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_query_service_pb2_grpc.AdmissionQueryServiceStub(channel)

    async def deliver(self, record: MirrorAnnotationSourceRecord) -> None:
        await self.stub.SuggestAdmissions(
            admissions_v1_admission_query_service_pb2.SuggestAdmissionsRequest(
                order_by=record.correlation_id,
            ),
            timeout=10,
        )


class MirrorAnnotationSourceDeploymentLifecycle:
    """Writes records to acme.modelregistry.v1.DeploymentLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_lifecycle_service_pb2_grpc.DeploymentLifecycleServiceStub(channel)

    async def deliver(self, record: MirrorAnnotationSourceRecord) -> None:
        await self.stub.RenewDeployment(
            modelregistry_v1_deployment_lifecycle_service_pb2.RenewDeploymentRequest(
                reason=record.correlation_id,
                details=modelregistry_v1_deployment_lifecycle_service_pb2.RenewDeploymentRequest.Details(
                    reason_code=record.source,
                ),
            ),
            timeout=10,
        )


class MirrorAnnotationSourceConfigSetQuery:
    """Hands records to acme.configuration.v1.ConfigSetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = configuration_v1_config_set_query_service_pb2_grpc.ConfigSetQueryServiceStub(channel)

    async def deliver(self, record: MirrorAnnotationSourceRecord) -> None:
        await self.stub.CountConfigSets(
            configuration_v1_config_set_query_service_pb2.CountConfigSetsRequest(
                filter=configuration_v1_config_set_query_service_pb2.CountConfigSetsRequest.Filter(
                    owner_id=record.source,
                ),
            ),
            timeout=10,
        )


async def mirror_annotation_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationValidationService/ScoreAnnotation and hands what it keeps to the sink of its
    kind.
    """
    reader = labeling_v1_annotation_validation_service_pb2_grpc.AnnotationValidationServiceStub(channel)
    response = await reader.ScoreAnnotation(
        labeling_v1_annotation_validation_service_pb2.ScoreAnnotationRequest(annotation_id="current-mirror-annotation-source"),
        timeout=10,
    )
    entry = MirrorAnnotationSourceRecord(
        source=response.annotation.source,
        correlation_id=response.annotation.correlation_id,
    )
    sinks: dict[str, MirrorAnnotationSourceDestination] = {
        "admission-query": MirrorAnnotationSourceAdmissionQuery(channel),
        "deployment-lifecycle": MirrorAnnotationSourceDeploymentLifecycle(channel),
        "config-set-query": MirrorAnnotationSourceConfigSetQuery(channel),
    }
    sink = sinks.get(os.environ.get("MIRROR_ANNOTATION_SOURCE_TARGET", ""))
    if sink is None:
        return
    await sink.deliver(entry)
