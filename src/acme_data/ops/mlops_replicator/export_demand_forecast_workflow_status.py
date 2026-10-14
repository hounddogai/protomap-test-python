"""Export demand forecast workflow status: reads
acme.forecasting.v1.DemandForecastWorkflowService/CancelDemandForecastWorkflow and hands what it keeps to the sink
of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.documents.v1 import document_query_service_pb2 as documents_v1_document_query_service_pb2
from acme.documents.v1 import document_query_service_pb2_grpc as documents_v1_document_query_service_pb2_grpc
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2 as forecasting_v1_demand_forecast_workflow_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2_grpc as forecasting_v1_demand_forecast_workflow_service_pb2_grpc,
)
from acme.telehealth.v1 import telehealth_pb2 as telehealth_v1_telehealth_pb2
from acme.telehealth.v1 import video_visit_service_pb2 as telehealth_v1_video_visit_service_pb2
from acme.telehealth.v1 import video_visit_service_pb2_grpc as telehealth_v1_video_visit_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportDemandForecastWorkflowStatusRecord:
    """What export_demand_forecast_workflow_status keeps of each CancelDemandForecastWorkflow response."""

    status: str
    message: str
    correlation_id: str


class ExportDemandForecastWorkflowStatusTarget(Protocol):
    """Where export_demand_forecast_workflow_status hands each record."""

    async def send(self, record: ExportDemandForecastWorkflowStatusRecord) -> None: ...


class ExportDemandForecastWorkflowStatusVideoVisit:
    """Hands records to acme.telehealth.v1.VideoVisitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_service_pb2_grpc.VideoVisitServiceStub(channel)

    async def send(self, record: ExportDemandForecastWorkflowStatusRecord) -> None:
        await self.stub.CloneVideoVisit(
            telehealth_v1_video_visit_service_pb2.CloneVideoVisitRequest(
                video_visit=telehealth_v1_telehealth_pb2.VideoVisit(title=record.status),
            ),
            timeout=5,
        )


class ExportDemandForecastWorkflowStatusDocumentQuery:
    """Writes records to acme.documents.v1.DocumentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_query_service_pb2_grpc.DocumentQueryServiceStub(channel)

    @retry_transient
    async def send(self, record: ExportDemandForecastWorkflowStatusRecord) -> None:
        await self.stub.SuggestDocuments(
            documents_v1_document_query_service_pb2.SuggestDocumentsRequest(
                filter=documents_v1_document_query_service_pb2.SuggestDocumentsRequest.Filter(owner_id=record.status),
            ),
            timeout=5,
        )


async def export_demand_forecast_workflow_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.DemandForecastWorkflowService/CancelDemandForecastWorkflow and hands what it keeps
    to the sink of its kind.
    """
    origin = forecasting_v1_demand_forecast_workflow_service_pb2_grpc.DemandForecastWorkflowServiceStub(channel)
    response = await origin.CancelDemandForecastWorkflow(
        forecasting_v1_demand_forecast_workflow_service_pb2.CancelDemandForecastWorkflowRequest(reason="live-export-demand-forecast-workflow-status"),
        timeout=5,
    )
    record = ExportDemandForecastWorkflowStatusRecord(
        status=normalize(response.outcome.status),
        message=response.outcome.message,
        correlation_id=response.result.correlation_id,
    )
    sinks: dict[str, ExportDemandForecastWorkflowStatusTarget] = {
        "video-visit": ExportDemandForecastWorkflowStatusVideoVisit(channel),
        "document-query": ExportDemandForecastWorkflowStatusDocumentQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "document-query":
            continue
        await sink.send(record)
