"""Settle data share source status: reads acme.datahub.v1.DataShareIntegrationService/DisconnectDataShareSource and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import data_share_integration_service_pb2 as datahub_v1_data_share_integration_service_pb2
from acme.datahub.v1 import (
    data_share_integration_service_pb2_grpc as datahub_v1_data_share_integration_service_pb2_grpc,
)
from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.datahub.v1 import notebook_approval_service_pb2 as datahub_v1_notebook_approval_service_pb2
from acme.datahub.v1 import notebook_approval_service_pb2_grpc as datahub_v1_notebook_approval_service_pb2_grpc
from acme.documents.v1 import document_query_service_pb2 as documents_v1_document_query_service_pb2
from acme.documents.v1 import document_query_service_pb2_grpc as documents_v1_document_query_service_pb2_grpc
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2 as modelregistry_v1_registered_model_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_lifecycle_service_pb2_grpc as modelregistry_v1_registered_model_lifecycle_service_pb2_grpc,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettleDataShareSourceStatusRecord:
    """What settle_data_share_source_status keeps of each DisconnectDataShareSource response."""

    status: str
    data_share_id: str
    message: str


class SettleDataShareSourceStatusWriter(Protocol):
    """Where settle_data_share_source_status hands each record."""

    async def deliver(self, record: SettleDataShareSourceStatusRecord) -> None: ...


class SettleDataShareSourceStatusNotebookApproval:
    """Passes records to acme.datahub.v1.NotebookApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_approval_service_pb2_grpc.NotebookApprovalServiceStub(channel)

    async def deliver(self, record: SettleDataShareSourceStatusRecord) -> None:
        await self.stub.DelegateNotebookApproval(
            datahub_v1_notebook_approval_service_pb2.DelegateNotebookApprovalRequest(
                notebook=datahub_v1_datahub_pb2.Notebook(notebook_id=record.data_share_id, number=record.status),
                details=datahub_v1_notebook_approval_service_pb2.DelegateNotebookApprovalRequest.Details(
                    approver_email=record.message,
                ),
            ),
            timeout=5,
        )


class SettleDataShareSourceStatusMetricSeriesAdmin:
    """Writes records to acme.metrics.v1.MetricSeriesAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)

    async def deliver(self, record: SettleDataShareSourceStatusRecord) -> None:
        await self.stub.PurgeMetricSeries(
            metrics_v1_metric_series_admin_service_pb2.PurgeMetricSeriesRequest(
                reason=record.status,
                metric_series_id=record.message,
                etag=record.data_share_id,
            ),
            timeout=5,
        )


class SettleDataShareSourceStatusDocumentQuery:
    """Writes records to acme.documents.v1.DocumentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_query_service_pb2_grpc.DocumentQueryServiceStub(channel)

    async def deliver(self, record: SettleDataShareSourceStatusRecord) -> None:
        await self.stub.FindDocuments(
            documents_v1_document_query_service_pb2.FindDocumentsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=5,
        )


class SettleDataShareSourceStatusRegisteredModelLifecycle:
    """Writes records to acme.modelregistry.v1.RegisteredModelLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_lifecycle_service_pb2_grpc.RegisteredModelLifecycleServiceStub(
            channel,
        )

    async def deliver(self, record: SettleDataShareSourceStatusRecord) -> None:
        await self.stub.ReinstateRegisteredModel(
            modelregistry_v1_registered_model_lifecycle_service_pb2.ReinstateRegisteredModelRequest(
                reason=record.status,
            ),
            timeout=5,
        )


class SettleDataShareSourceStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: SettleDataShareSourceStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def settle_data_share_source_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.DataShareIntegrationService/DisconnectDataShareSource and hands what it keeps to the
    sink of its kind.
    """
    origin = datahub_v1_data_share_integration_service_pb2_grpc.DataShareIntegrationServiceStub(channel)
    got = await origin.DisconnectDataShareSource(
        datahub_v1_data_share_integration_service_pb2.DisconnectDataShareSourceRequest(data_share_id="live-settle-data-share-source-status"),
        timeout=5,
    )
    record = SettleDataShareSourceStatusRecord(
        status=got.outcome.status,
        data_share_id=got.data_share.data_share_id,
        message=got.outcome.message,
    )
    await deliver_settle_data_share_source_status(channel, "registered-model-lifecycle", record)


async def deliver_settle_data_share_source_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: SettleDataShareSourceStatusRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: SettleDataShareSourceStatusWriter
    match kind:
        case "notebook-approval":
            sink = SettleDataShareSourceStatusNotebookApproval(channel)
        case "metric-series-admin":
            sink = SettleDataShareSourceStatusMetricSeriesAdmin(channel)
        case "document-query":
            sink = SettleDataShareSourceStatusDocumentQuery(channel)
        case "registered-model-lifecycle":
            sink = SettleDataShareSourceStatusRegisteredModelLifecycle(channel)
        case _:
            sink = SettleDataShareSourceStatusLogOnly()
    await sink.deliver(record)
