"""Export box office sale status: reads acme.boxoffice.v1.BoxOfficeSaleService/DeleteBoxOfficeSale and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.billing.v1 import billing_account_service_pb2 as billing_v1_billing_account_service_pb2
from acme.billing.v1 import billing_account_service_pb2_grpc as billing_v1_billing_account_service_pb2_grpc
from acme.boxoffice.v1 import box_office_sale_service_pb2 as boxoffice_v1_box_office_sale_service_pb2
from acme.boxoffice.v1 import box_office_sale_service_pb2_grpc as boxoffice_v1_box_office_sale_service_pb2_grpc
from acme.datahub.v1 import data_share_reporting_service_pb2 as datahub_v1_data_share_reporting_service_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2_grpc as datahub_v1_data_share_reporting_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.labeling.v1 import labeling_task_calculation_service_pb2 as labeling_v1_labeling_task_calculation_service_pb2
from acme.labeling.v1 import (
    labeling_task_calculation_service_pb2_grpc as labeling_v1_labeling_task_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportBoxOfficeSaleStatusRecord:
    """What export_box_office_sale_status keeps of each DeleteBoxOfficeSale response."""

    status: str
    correlation_id: str


class ExportBoxOfficeSaleStatusSink(Protocol):
    """Where export_box_office_sale_status hands each record."""

    async def write(self, record: ExportBoxOfficeSaleStatusRecord) -> None: ...


class ExportBoxOfficeSaleStatusBillingAccount:
    """Sends records to acme.billing.v1.BillingAccountService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = billing_v1_billing_account_service_pb2_grpc.BillingAccountServiceStub(channel)

    async def write(self, record: ExportBoxOfficeSaleStatusRecord) -> None:
        await self.stub.ListBillingAccounts(
            billing_v1_billing_account_service_pb2.ListBillingAccountsRequest(
                filter=billing_v1_billing_account_service_pb2.ListBillingAccountsRequest.Filter(
                    query=record.correlation_id,
                    owner_id=record.status,
                ),
            ),
            timeout=5,
        )


class ExportBoxOfficeSaleStatusDataShareReporting:
    """Hands records to acme.datahub.v1.DataShareReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_reporting_service_pb2_grpc.DataShareReportingServiceStub(channel)

    @retry_transient
    async def write(self, record: ExportBoxOfficeSaleStatusRecord) -> None:
        await self.stub.DeleteDataShareReport(
            datahub_v1_data_share_reporting_service_pb2.DeleteDataShareReportRequest(
                reason=record.status,
            ),
            timeout=5,
        )


class ExportBoxOfficeSaleStatusLabelingTaskCalculation:
    """Passes records to acme.labeling.v1.LabelingTaskCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_calculation_service_pb2_grpc.LabelingTaskCalculationServiceStub(channel)

    async def write(self, record: ExportBoxOfficeSaleStatusRecord) -> None:
        await self.stub.CompareLabelingTaskOptions(
            labeling_v1_labeling_task_calculation_service_pb2.CompareLabelingTaskOptionsRequest(
                labeling_task=labeling_v1_labeling_pb2.LabelingTask(subject=record.status),
                details=labeling_v1_labeling_task_calculation_service_pb2.CompareLabelingTaskOptionsRequest.Details(
                    currency_code=record.correlation_id,
                ),
            ),
            timeout=5,
        )


class ExportBoxOfficeSaleStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: ExportBoxOfficeSaleStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def export_box_office_sale_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.boxoffice.v1.BoxOfficeSaleService/DeleteBoxOfficeSale and hands what it keeps to the sink of its
    kind.
    """
    upstream = boxoffice_v1_box_office_sale_service_pb2_grpc.BoxOfficeSaleServiceStub(channel)
    response = await upstream.DeleteBoxOfficeSale(
        boxoffice_v1_box_office_sale_service_pb2.DeleteBoxOfficeSaleRequest(reason="primary-export-box-office-sale-status"),
        timeout=5,
    )
    row = ExportBoxOfficeSaleStatusRecord(
        status=response.result.status,
        correlation_id=response.result.correlation_id,
    )
    await dispatch_export_box_office_sale_status(channel, "billing-account", row)


async def dispatch_export_box_office_sale_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportBoxOfficeSaleStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = ExportBoxOfficeSaleStatusLogOnly().write
    if kind == "billing-account":
        write = ExportBoxOfficeSaleStatusBillingAccount(channel).write
    elif kind == "data-share-reporting":
        write = ExportBoxOfficeSaleStatusDataShareReporting(channel).write
    elif kind == "labeling-task-calculation":
        write = ExportBoxOfficeSaleStatusLabelingTaskCalculation(channel).write
    await write(record)
