"""Route feature view workflow id: reads acme.featurestore.v1.FeatureViewWorkflowService/ResumeFeatureViewWorkflow
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.broadcasts.v1 import broadcast_query_service_pb2 as broadcasts_v1_broadcast_query_service_pb2
from acme.broadcasts.v1 import broadcast_query_service_pb2_grpc as broadcasts_v1_broadcast_query_service_pb2_grpc
from acme.customers.v1 import (
    consent_record_calculation_service_pb2 as customers_v1_consent_record_calculation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_calculation_service_pb2_grpc as customers_v1_consent_record_calculation_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.featurestore.v1 import feature_view_workflow_service_pb2 as featurestore_v1_feature_view_workflow_service_pb2
from acme.featurestore.v1 import (
    feature_view_workflow_service_pb2_grpc as featurestore_v1_feature_view_workflow_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_calculation_service_pb2 as labeling_v1_label_set_calculation_service_pb2
from acme.labeling.v1 import (
    label_set_calculation_service_pb2_grpc as labeling_v1_label_set_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2


@dataclass(frozen=True)
class RouteFeatureViewWorkflowIdRecord:
    """What route_feature_view_workflow_id keeps of each ResumeFeatureViewWorkflow response."""

    reference_id: str
    message: str
    status: str
    correlation_id: str


class RouteFeatureViewWorkflowIdSink(Protocol):
    """Where route_feature_view_workflow_id hands each record."""

    async def forward(self, record: RouteFeatureViewWorkflowIdRecord) -> None: ...


class RouteFeatureViewWorkflowIdConsentRecordCalculation:
    """Writes records to acme.customers.v1.ConsentRecordCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_calculation_service_pb2_grpc.ConsentRecordCalculationServiceStub(
            channel,
        )

    async def forward(self, record: RouteFeatureViewWorkflowIdRecord) -> None:
        await self.stub.CompareConsentRecordOptions(
            customers_v1_consent_record_calculation_service_pb2.CompareConsentRecordOptionsRequest(
                consent_record=customers_v1_customers_pb2.ConsentRecord(
                    correlation_id=record.reference_id,
                    kind=record.status,
                ),
                reason=record.message,
            ),
            timeout=15,
        )


class RouteFeatureViewWorkflowIdLabelSetCalculation:
    """Sends records to acme.labeling.v1.LabelSetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_calculation_service_pb2_grpc.LabelSetCalculationServiceStub(channel)

    async def forward(self, record: RouteFeatureViewWorkflowIdRecord) -> None:
        await self.stub.CalculateLabelSet(
            labeling_v1_label_set_calculation_service_pb2.CalculateLabelSetRequest(
                label_set=labeling_v1_labeling_pb2.LabelSet(name=record.reference_id, label_set_id=record.message),
                reason=record.correlation_id,
            ),
            timeout=15,
        )


class RouteFeatureViewWorkflowIdBroadcastQuery:
    """Writes records to acme.broadcasts.v1.BroadcastQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = broadcasts_v1_broadcast_query_service_pb2_grpc.BroadcastQueryServiceStub(channel)

    async def forward(self, record: RouteFeatureViewWorkflowIdRecord) -> None:
        await self.stub.CountBroadcasts(
            broadcasts_v1_broadcast_query_service_pb2.CountBroadcastsRequest(
                filter=broadcasts_v1_broadcast_query_service_pb2.CountBroadcastsRequest.Filter(
                    query=record.reference_id,
                    owner_id=record.correlation_id,
                ),
            ),
            timeout=15,
        )


async def route_feature_view_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewWorkflowService/ResumeFeatureViewWorkflow and hands what it keeps to
    the sink of its kind.
    """
    source = featurestore_v1_feature_view_workflow_service_pb2_grpc.FeatureViewWorkflowServiceStub(channel)
    reply = await source.ResumeFeatureViewWorkflow(
        featurestore_v1_feature_view_workflow_service_pb2.ResumeFeatureViewWorkflowRequest(feature_view_id="nightly-route-feature-view-workflow-id"),
        timeout=15,
    )
    row = RouteFeatureViewWorkflowIdRecord(
        reference_id=reply.outcome.reference_id,
        message=reply.result.message,
        status=reply.result.status,
        correlation_id=reply.result.correlation_id,
    )
    sinks: dict[str, RouteFeatureViewWorkflowIdSink] = {
        "consent-record-calculation": RouteFeatureViewWorkflowIdConsentRecordCalculation(channel),
        "label-set-calculation": RouteFeatureViewWorkflowIdLabelSetCalculation(channel),
        "broadcast-query": RouteFeatureViewWorkflowIdBroadcastQuery(channel),
    }
    await route_route_feature_view_workflow_id(row, "label-set-calculation", sinks)


async def route_route_feature_view_workflow_id(
    record: RouteFeatureViewWorkflowIdRecord,
    kind: str,
    sinks: dict[str,
    RouteFeatureViewWorkflowIdSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].forward(record)
