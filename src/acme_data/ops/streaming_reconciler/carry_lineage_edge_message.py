"""Carry lineage edge message: reads acme.lineage.v1.LineageEdgeLifecycleService/RenewLineageEdge and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_validation_service_pb2 as analytics_v1_cohort_validation_service_pb2
from acme.analytics.v1 import cohort_validation_service_pb2_grpc as analytics_v1_cohort_validation_service_pb2_grpc
from acme.concessions.v1 import concession_stand_service_pb2 as concessions_v1_concession_stand_service_pb2
from acme.concessions.v1 import concession_stand_service_pb2_grpc as concessions_v1_concession_stand_service_pb2_grpc
from acme.concessions.v1 import concessions_pb2 as concessions_v1_concessions_pb2
from acme.featurestore.v1 import feature_view_workflow_service_pb2 as featurestore_v1_feature_view_workflow_service_pb2
from acme.featurestore.v1 import (
    feature_view_workflow_service_pb2_grpc as featurestore_v1_feature_view_workflow_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.lineage.v1 import lineage_edge_lifecycle_service_pb2 as lineage_v1_lineage_edge_lifecycle_service_pb2
from acme.lineage.v1 import (
    lineage_edge_lifecycle_service_pb2_grpc as lineage_v1_lineage_edge_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CarryLineageEdgeMessageRecord:
    """What carry_lineage_edge_message keeps of each RenewLineageEdge response."""

    message: str
    kind: str
    result_message: str


class CarryLineageEdgeMessageSink(Protocol):
    """Where carry_lineage_edge_message hands each record."""

    async def apply(self, record: CarryLineageEdgeMessageRecord) -> None: ...


class CarryLineageEdgeMessageFeatureViewWorkflow:
    """Passes records to acme.featurestore.v1.FeatureViewWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_workflow_service_pb2_grpc.FeatureViewWorkflowServiceStub(channel)

    async def apply(self, record: CarryLineageEdgeMessageRecord) -> None:
        await self.stub.PauseFeatureViewWorkflow(
            featurestore_v1_feature_view_workflow_service_pb2.PauseFeatureViewWorkflowRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(feature_view_id=record.message),
                details=featurestore_v1_feature_view_workflow_service_pb2.PauseFeatureViewWorkflowRequest.Details(
                    step=record.result_message,
                ),
            ),
            timeout=5,
        )


class CarryLineageEdgeMessageConcessionStand:
    """Writes records to acme.concessions.v1.ConcessionStandService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = concessions_v1_concession_stand_service_pb2_grpc.ConcessionStandServiceStub(channel)

    async def apply(self, record: CarryLineageEdgeMessageRecord) -> None:
        await self.stub.CreateConcessionStand(
            concessions_v1_concession_stand_service_pb2.CreateConcessionStandRequest(
                concession_stand=concessions_v1_concessions_pb2.ConcessionStand(concession_stand_id=record.kind),
                request_id=record.result_message,
            ),
            timeout=5,
        )


class CarryLineageEdgeMessageCohortValidation:
    """Sends records to acme.analytics.v1.CohortValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_validation_service_pb2_grpc.CohortValidationServiceStub(channel)

    async def apply(self, record: CarryLineageEdgeMessageRecord) -> None:
        await self.stub.PreviewCohort(
            analytics_v1_cohort_validation_service_pb2.PreviewCohortRequest(
                cohort=analytics_v1_analytics_pb2.Cohort(cohort_id=record.result_message, description=record.message),
                reason=record.kind,
            ),
            timeout=5,
        )


async def carry_lineage_edge_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeLifecycleService/RenewLineageEdge and hands what it keeps to the sink of its
    kind.
    """
    source = lineage_v1_lineage_edge_lifecycle_service_pb2_grpc.LineageEdgeLifecycleServiceStub(channel)
    reply = await source.RenewLineageEdge(
        lineage_v1_lineage_edge_lifecycle_service_pb2.RenewLineageEdgeRequest(reason="primary-carry-lineage-edge-message"),
        timeout=5,
    )
    entry = CarryLineageEdgeMessageRecord(
        message=reply.outcome.message,
        kind=normalize(reply.lineage_edge.kind),
        result_message=reply.result.message,
    )
    sinks: dict[str, CarryLineageEdgeMessageSink] = {
        "feature-view-workflow": CarryLineageEdgeMessageFeatureViewWorkflow(channel),
        "concession-stand": CarryLineageEdgeMessageConcessionStand(channel),
        "cohort-validation": CarryLineageEdgeMessageCohortValidation(channel),
    }
    sink = sinks.get(os.environ.get("CARRY_LINEAGE_EDGE_MESSAGE_TARGET", ""))
    if sink is None:
        return
    await sink.apply(entry)
