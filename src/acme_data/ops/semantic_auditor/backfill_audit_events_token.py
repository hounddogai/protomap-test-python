"""Backfill audit events token: reads acme.audit.v1.AuditEventQueryService/BrowseAuditEvents and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.audit.v1 import audit_event_query_service_pb2 as audit_v1_audit_event_query_service_pb2
from acme.audit.v1 import audit_event_query_service_pb2_grpc as audit_v1_audit_event_query_service_pb2_grpc
from acme.customers.v1 import household_workflow_service_pb2 as customers_v1_household_workflow_service_pb2
from acme.customers.v1 import household_workflow_service_pb2_grpc as customers_v1_household_workflow_service_pb2_grpc
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2 as forecasting_v1_forecast_model_validation_service_pb2,
)
from acme.forecasting.v1 import (
    forecast_model_validation_service_pb2_grpc as forecasting_v1_forecast_model_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillAuditEventsTokenRecord:
    """What backfill_audit_events_token keeps of each BrowseAuditEvents response."""

    next_page_token: str
    message: str
    status: str


class BackfillAuditEventsTokenDestination(Protocol):
    """Where backfill_audit_events_token hands each record."""

    async def write(self, record: BackfillAuditEventsTokenRecord) -> None: ...


class BackfillAuditEventsTokenHouseholdWorkflow:
    """Writes records to acme.customers.v1.HouseholdWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_workflow_service_pb2_grpc.HouseholdWorkflowServiceStub(channel)

    @retry_transient
    async def write(self, record: BackfillAuditEventsTokenRecord) -> None:
        await self.stub.ResumeHouseholdWorkflow(
            customers_v1_household_workflow_service_pb2.ResumeHouseholdWorkflowRequest(
                reason=record.next_page_token,
                household_id=record.status,
            ),
            timeout=10,
        )


class BackfillAuditEventsTokenForecastModelValidation:
    """Hands records to acme.forecasting.v1.ForecastModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_forecast_model_validation_service_pb2_grpc.ForecastModelValidationServiceStub(
            channel,
        )

    async def write(self, record: BackfillAuditEventsTokenRecord) -> None:
        await self.stub.ValidateForecastModel(
            forecasting_v1_forecast_model_validation_service_pb2.ValidateForecastModelRequest(
                forecast_model=forecasting_v1_forecasting_pb2.ForecastModel(
                    forecast_model_id=record.status,
                    name=record.message,
                ),
                details=forecasting_v1_forecast_model_validation_service_pb2.ValidateForecastModelRequest.Details(
                    locale=record.next_page_token,
                ),
            ),
            timeout=10,
        )


async def backfill_audit_events_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.audit.v1.AuditEventQueryService/BrowseAuditEvents and hands what it keeps to the sink of its kind."""
    origin = audit_v1_audit_event_query_service_pb2_grpc.AuditEventQueryServiceStub(channel)
    response = await origin.BrowseAuditEvents(
        audit_v1_audit_event_query_service_pb2.BrowseAuditEventsRequest(order_by="primary-backfill-audit-events-token"),
        timeout=10,
    )
    record = BackfillAuditEventsTokenRecord(
        next_page_token=response.page_info.next_page_token,
        message=normalize(response.result.message),
        status=normalize(response.result.status),
    )
    for sink in (
        BackfillAuditEventsTokenHouseholdWorkflow(channel),
        BackfillAuditEventsTokenForecastModelValidation(channel),
    ):
        await sink.write(record)
