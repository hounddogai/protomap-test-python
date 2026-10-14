"""Copy lineage node name: reads acme.lineage.v1.LineageNodeQueryService/PeekLineageNode and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.labeling.v1 import annotation_lifecycle_service_pb2 as labeling_v1_annotation_lifecycle_service_pb2
from acme.labeling.v1 import annotation_lifecycle_service_pb2_grpc as labeling_v1_annotation_lifecycle_service_pb2_grpc
from acme.lineage.v1 import lineage_node_query_service_pb2 as lineage_v1_lineage_node_query_service_pb2
from acme.lineage.v1 import lineage_node_query_service_pb2_grpc as lineage_v1_lineage_node_query_service_pb2_grpc
from acme.lineage.v1 import lineage_node_reporting_service_pb2 as lineage_v1_lineage_node_reporting_service_pb2
from acme.lineage.v1 import (
    lineage_node_reporting_service_pb2_grpc as lineage_v1_lineage_node_reporting_service_pb2_grpc,
)
from acme.recommendations.v1 import (
    recommendation_model_query_service_pb2 as recommendations_v1_recommendation_model_query_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_query_service_pb2_grpc as recommendations_v1_recommendation_model_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyLineageNodeNameRecord:
    """What copy_lineage_node_name keeps of each PeekLineageNode response."""

    name: str
    status: str


class CopyLineageNodeNameSink(Protocol):
    """Where copy_lineage_node_name hands each record."""

    async def write(self, record: CopyLineageNodeNameRecord) -> None: ...


class CopyLineageNodeNameLineageNodeReporting:
    """Sends records to acme.lineage.v1.LineageNodeReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_reporting_service_pb2_grpc.LineageNodeReportingServiceStub(channel)

    async def write(self, record: CopyLineageNodeNameRecord) -> None:
        await self.stub.DeleteLineageNodeReport(
            lineage_v1_lineage_node_reporting_service_pb2.DeleteLineageNodeReportRequest(
                etag=record.name,
                reason=record.status,
            ),
            timeout=5,
        )


class CopyLineageNodeNameRecommendationModelQuery:
    """Hands records to acme.recommendations.v1.RecommendationModelQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_query_service_pb2_grpc.RecommendationModelQueryServiceStub(
            channel,
        )

    @retry_transient
    async def write(self, record: CopyLineageNodeNameRecord) -> None:
        await self.stub.SuggestRecommendationModels(
            recommendations_v1_recommendation_model_query_service_pb2.SuggestRecommendationModelsRequest(
                filter=recommendations_v1_recommendation_model_query_service_pb2.SuggestRecommendationModelsRequest.Filter(
                    query=record.status,
                ),
                order_by=record.name,
            ),
            timeout=5,
        )


class CopyLineageNodeNameAnnotationLifecycle:
    """Hands records to acme.labeling.v1.AnnotationLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_lifecycle_service_pb2_grpc.AnnotationLifecycleServiceStub(channel)

    @retry_transient
    async def write(self, record: CopyLineageNodeNameRecord) -> None:
        await self.stub.ActivateAnnotation(
            labeling_v1_annotation_lifecycle_service_pb2.ActivateAnnotationRequest(
                annotation_id=record.status,
                details=labeling_v1_annotation_lifecycle_service_pb2.ActivateAnnotationRequest.Details(
                    reason_code=record.name,
                ),
            ),
            timeout=5,
        )


async def copy_lineage_node_name(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageNodeQueryService/PeekLineageNode and hands what it keeps to the sink of its kind."""
    reader = lineage_v1_lineage_node_query_service_pb2_grpc.LineageNodeQueryServiceStub(channel)
    reply = await reader.PeekLineageNode(
        lineage_v1_lineage_node_query_service_pb2.PeekLineageNodeRequest(lineage_node_id="default-copy-lineage-node-name"),
        timeout=5,
    )
    row = CopyLineageNodeNameRecord(
        name=normalize(reply.lineage_node.name),
        status=reply.result.status,
    )
    await act_on_copy_lineage_node_name(channel, "lineage-node-reporting", row)


async def act_on_copy_lineage_node_name(
    channel: grpc.aio.Channel,
    kind: str,
    record: CopyLineageNodeNameRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "lineage-node-reporting": lambda: CopyLineageNodeNameLineageNodeReporting(channel).write(record),
        "recommendation-model-query": lambda: CopyLineageNodeNameRecommendationModelQuery(channel).write(record),
        "annotation-lifecycle": lambda: CopyLineageNodeNameAnnotationLifecycle(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
