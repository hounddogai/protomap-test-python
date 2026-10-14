"""Copy lineage edges status: reads acme.lineage.v1.LineageEdgeQueryService/CountLineageEdges and hands what it
keeps to acme.pipelines.v1.PipelineQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.lineage.v1 import lineage_edge_query_service_pb2 as lineage_v1_lineage_edge_query_service_pb2
from acme.lineage.v1 import lineage_edge_query_service_pb2_grpc as lineage_v1_lineage_edge_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_query_service_pb2 as pipelines_v1_pipeline_query_service_pb2
from acme.pipelines.v1 import pipeline_query_service_pb2_grpc as pipelines_v1_pipeline_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class CopyLineageEdgesStatusRecord:
    """What copy_lineage_edges_status keeps of each CountLineageEdges response."""

    status: str
    correlation_id: str
    message: str


class CopyLineageEdgesStatusPipelineQuery:
    """Passes records to acme.pipelines.v1.PipelineQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_query_service_pb2_grpc.PipelineQueryServiceStub(channel)

    async def send(self, record: CopyLineageEdgesStatusRecord) -> None:
        await self.stub.LookupPipeline(
            pipelines_v1_pipeline_query_service_pb2.LookupPipelineRequest(
                pipeline_id=record.status,
            ),
            timeout=15,
        )


async def copy_lineage_edges_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.LineageEdgeQueryService/CountLineageEdges and hands what it keeps to
    acme.pipelines.v1.PipelineQueryService.
    """
    reader = lineage_v1_lineage_edge_query_service_pb2_grpc.LineageEdgeQueryServiceStub(channel)
    reply = await reader.CountLineageEdges(
        lineage_v1_lineage_edge_query_service_pb2.CountLineageEdgesRequest(order_by="primary-copy-lineage-edges-status"),
        timeout=15,
    )
    record = CopyLineageEdgesStatusRecord(
        status=reply.result.status,
        correlation_id=reply.result.correlation_id,
        message=normalize(reply.result.message),
    )
    await CopyLineageEdgesStatusPipelineQuery(channel).send(record)
