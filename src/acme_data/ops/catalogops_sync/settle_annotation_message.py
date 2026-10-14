"""Settle annotation message: reads acme.labeling.v1.AnnotationLifecycleService/SuspendAnnotation and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.corporateevents.v1 import corporate_event_service_pb2 as corporateevents_v1_corporate_event_service_pb2
from acme.corporateevents.v1 import (
    corporate_event_service_pb2_grpc as corporateevents_v1_corporate_event_service_pb2_grpc,
)
from acme.corporateevents.v1 import corporateevents_pb2 as corporateevents_v1_corporateevents_pb2
from acme.datahub.v1 import notebook_query_service_pb2 as datahub_v1_notebook_query_service_pb2
from acme.datahub.v1 import notebook_query_service_pb2_grpc as datahub_v1_notebook_query_service_pb2_grpc
from acme.labeling.v1 import annotation_lifecycle_service_pb2 as labeling_v1_annotation_lifecycle_service_pb2
from acme.labeling.v1 import annotation_lifecycle_service_pb2_grpc as labeling_v1_annotation_lifecycle_service_pb2_grpc
from acme.lineage.v1 import lineage_edge_import_service_pb2 as lineage_v1_lineage_edge_import_service_pb2
from acme.lineage.v1 import lineage_edge_import_service_pb2_grpc as lineage_v1_lineage_edge_import_service_pb2_grpc
from acme.maintenance.v1 import work_order_query_service_pb2 as maintenance_v1_work_order_query_service_pb2
from acme.maintenance.v1 import work_order_query_service_pb2_grpc as maintenance_v1_work_order_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettleAnnotationMessageRecord:
    """What settle_annotation_message keeps of each SuspendAnnotation response."""

    message: str
    correlation_id: str
    outcome_message: str


class SettleAnnotationMessageTarget(Protocol):
    """Where settle_annotation_message hands each record."""

    async def apply(self, record: SettleAnnotationMessageRecord) -> None: ...


class SettleAnnotationMessageNotebookQuery:
    """Writes records to acme.datahub.v1.NotebookQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_query_service_pb2_grpc.NotebookQueryServiceStub(channel)

    async def apply(self, record: SettleAnnotationMessageRecord) -> None:
        await self.stub.SuggestNotebooks(
            datahub_v1_notebook_query_service_pb2.SuggestNotebooksRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.outcome_message),
            ),
            timeout=5,
        )


class SettleAnnotationMessageLineageEdgeImport:
    """Hands records to acme.lineage.v1.LineageEdgeImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_import_service_pb2_grpc.LineageEdgeImportServiceStub(channel)

    @retry_transient
    async def apply(self, record: SettleAnnotationMessageRecord) -> None:
        await self.stub.RetryLineageEdgeImport(
            lineage_v1_lineage_edge_import_service_pb2.RetryLineageEdgeImportRequest(
                lineage_edge_id=record.correlation_id,
                reason=record.outcome_message,
            ),
            timeout=5,
        )


class SettleAnnotationMessageCorporateEvent:
    """Sends records to acme.corporateevents.v1.CorporateEventService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = corporateevents_v1_corporate_event_service_pb2_grpc.CorporateEventServiceStub(channel)

    async def apply(self, record: SettleAnnotationMessageRecord) -> None:
        await self.stub.CloneCorporateEvent(
            corporateevents_v1_corporate_event_service_pb2.CloneCorporateEventRequest(
                corporate_event=corporateevents_v1_corporateevents_pb2.CorporateEvent(
                    corporate_event_id=record.correlation_id,
                ),
                request_id=record.outcome_message,
            ),
            timeout=5,
        )


class SettleAnnotationMessageWorkOrderQuery:
    """Hands records to acme.maintenance.v1.WorkOrderQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = maintenance_v1_work_order_query_service_pb2_grpc.WorkOrderQueryServiceStub(channel)

    @retry_transient
    async def apply(self, record: SettleAnnotationMessageRecord) -> None:
        await self.stub.BrowseWorkOrders(
            maintenance_v1_work_order_query_service_pb2.BrowseWorkOrdersRequest(
                filter=maintenance_v1_work_order_query_service_pb2.BrowseWorkOrdersRequest.Filter(
                    query=record.correlation_id,
                    region=record.outcome_message,
                    owner_id=record.message,
                ),
            ),
            timeout=5,
        )


async def settle_annotation_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.AnnotationLifecycleService/SuspendAnnotation and hands what it keeps to the sink of
    its kind.
    """
    reader = labeling_v1_annotation_lifecycle_service_pb2_grpc.AnnotationLifecycleServiceStub(channel)
    reply = await reader.SuspendAnnotation(
        labeling_v1_annotation_lifecycle_service_pb2.SuspendAnnotationRequest(reason="default-settle-annotation-message"),
        timeout=5,
    )
    item = SettleAnnotationMessageRecord(
        message=reply.result.message,
        correlation_id=reply.annotation.correlation_id,
        outcome_message=reply.outcome.message,
    )
    sinks: dict[str, SettleAnnotationMessageTarget] = {
        "notebook-query": SettleAnnotationMessageNotebookQuery(channel),
        "lineage-edge-import": SettleAnnotationMessageLineageEdgeImport(channel),
        "corporate-event": SettleAnnotationMessageCorporateEvent(channel),
        "work-order-query": SettleAnnotationMessageWorkOrderQuery(channel),
    }
    await route_settle_annotation_message(item, "work-order-query", sinks)


async def route_settle_annotation_message(
    record: SettleAnnotationMessageRecord,
    kind: str,
    sinks: dict[str,
    SettleAnnotationMessageTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.apply(record)
