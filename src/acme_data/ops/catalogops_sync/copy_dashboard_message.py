"""Copy dashboard message: reads acme.metrics.v1.DashboardAdminService/ReassignDashboard and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.compliance.v1 import (
    compliance_case_calculation_service_pb2 as compliance_v1_compliance_case_calculation_service_pb2,
)
from acme.compliance.v1 import (
    compliance_case_calculation_service_pb2_grpc as compliance_v1_compliance_case_calculation_service_pb2_grpc,
)
from acme.datahub.v1 import notebook_query_service_pb2 as datahub_v1_notebook_query_service_pb2
from acme.datahub.v1 import notebook_query_service_pb2_grpc as datahub_v1_notebook_query_service_pb2_grpc
from acme.documents.v1 import document_validation_service_pb2 as documents_v1_document_validation_service_pb2
from acme.documents.v1 import document_validation_service_pb2_grpc as documents_v1_document_validation_service_pb2_grpc
from acme.metrics.v1 import dashboard_admin_service_pb2 as metrics_v1_dashboard_admin_service_pb2
from acme.metrics.v1 import dashboard_admin_service_pb2_grpc as metrics_v1_dashboard_admin_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CopyDashboardMessageRecord:
    """What copy_dashboard_message keeps of each ReassignDashboard response."""

    message: str
    outcome_message: str


class CopyDashboardMessageDestination(Protocol):
    """Where copy_dashboard_message hands each record."""

    async def write(self, record: CopyDashboardMessageRecord) -> None: ...


class CopyDashboardMessageComplianceCaseCalculation:
    """Hands records to acme.compliance.v1.ComplianceCaseCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = compliance_v1_compliance_case_calculation_service_pb2_grpc.ComplianceCaseCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def write(self, record: CopyDashboardMessageRecord) -> None:
        await self.stub.GetComplianceCaseRates(
            compliance_v1_compliance_case_calculation_service_pb2.GetComplianceCaseRatesRequest(
                compliance_case_id=record.message,
            ),
            timeout=30,
        )


class CopyDashboardMessageDocumentValidation:
    """Hands records to acme.documents.v1.DocumentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_validation_service_pb2_grpc.DocumentValidationServiceStub(channel)

    async def write(self, record: CopyDashboardMessageRecord) -> None:
        await self.stub.GetDocumentRules(
            documents_v1_document_validation_service_pb2.GetDocumentRulesRequest(
                document_id=record.outcome_message,
            ),
            timeout=30,
        )


class CopyDashboardMessageNotebookQuery:
    """Hands records to acme.datahub.v1.NotebookQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_notebook_query_service_pb2_grpc.NotebookQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: CopyDashboardMessageRecord) -> None:
        await self.stub.SuggestNotebooks(
            datahub_v1_notebook_query_service_pb2.SuggestNotebooksRequest(
                filter=datahub_v1_notebook_query_service_pb2.SuggestNotebooksRequest.Filter(query=record.message),
                order_by=record.outcome_message,
            ),
            timeout=30,
        )


async def copy_dashboard_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.DashboardAdminService/ReassignDashboard and hands what it keeps to the sink of its kind."""
    upstream = metrics_v1_dashboard_admin_service_pb2_grpc.DashboardAdminServiceStub(channel)
    response = await upstream.ReassignDashboard(
        metrics_v1_dashboard_admin_service_pb2.ReassignDashboardRequest(reason="nightly-copy-dashboard-message"),
        timeout=30,
    )
    item = CopyDashboardMessageRecord(
        message=response.result.message,
        outcome_message=response.outcome.message,
    )
    sinks: list[CopyDashboardMessageDestination] = [
        CopyDashboardMessageComplianceCaseCalculation(channel),
        CopyDashboardMessageDocumentValidation(channel),
        CopyDashboardMessageNotebookQuery(channel),
    ]
    await sinks[2].write(item)
