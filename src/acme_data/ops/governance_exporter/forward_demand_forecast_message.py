"""Forward demand forecast message: reads acme.forecasting.v1.DemandForecastService/DeleteDemandForecast and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_service_pb2 as admissions_v1_admission_service_pb2
from acme.admissions.v1 import admission_service_pb2_grpc as admissions_v1_admission_service_pb2_grpc
from acme.analytics.v1 import funnel_approval_service_pb2 as analytics_v1_funnel_approval_service_pb2
from acme.analytics.v1 import funnel_approval_service_pb2_grpc as analytics_v1_funnel_approval_service_pb2_grpc
from acme.customers.v1 import customer_validation_service_pb2 as customers_v1_customer_validation_service_pb2
from acme.customers.v1 import customer_validation_service_pb2_grpc as customers_v1_customer_validation_service_pb2_grpc
from acme.datahub.v1 import data_share_notification_service_pb2 as datahub_v1_data_share_notification_service_pb2
from acme.datahub.v1 import (
    data_share_notification_service_pb2_grpc as datahub_v1_data_share_notification_service_pb2_grpc,
)
from acme.forecasting.v1 import demand_forecast_service_pb2 as forecasting_v1_demand_forecast_service_pb2
from acme.forecasting.v1 import demand_forecast_service_pb2_grpc as forecasting_v1_demand_forecast_service_pb2_grpc

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ForwardDemandForecastMessageRecord:
    """What forward_demand_forecast_message keeps of each DeleteDemandForecast response."""

    message: str
    status: str


class ForwardDemandForecastMessageDestination(Protocol):
    """Where forward_demand_forecast_message hands each record."""

    async def forward(self, record: ForwardDemandForecastMessageRecord) -> None: ...


class ForwardDemandForecastMessageCustomerValidation:
    """Passes records to acme.customers.v1.CustomerValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_validation_service_pb2_grpc.CustomerValidationServiceStub(channel)

    async def forward(self, record: ForwardDemandForecastMessageRecord) -> None:
        await self.stub.PreviewCustomer(
            customers_v1_customer_validation_service_pb2.PreviewCustomerRequest(
                details=customers_v1_customer_validation_service_pb2.PreviewCustomerRequest.Details(
                    locale=record.message,
                ),
            ),
            timeout=15,
        )


class ForwardDemandForecastMessageAdmission:
    """Passes records to acme.admissions.v1.AdmissionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = admissions_v1_admission_service_pb2_grpc.AdmissionServiceStub(channel)

    async def forward(self, record: ForwardDemandForecastMessageRecord) -> None:
        await self.stub.DeleteAdmission(
            admissions_v1_admission_service_pb2.DeleteAdmissionRequest(
                etag=record.status,
                admission_id=record.message,
            ),
            timeout=15,
        )


class ForwardDemandForecastMessageDataShareNotification:
    """Passes records to acme.datahub.v1.DataShareNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_notification_service_pb2_grpc.DataShareNotificationServiceStub(channel)

    async def forward(self, record: ForwardDemandForecastMessageRecord) -> None:
        await self.stub.GetDataSharePreferences(
            datahub_v1_data_share_notification_service_pb2.GetDataSharePreferencesRequest(
                data_share_id=record.message,
            ),
            timeout=15,
        )


class ForwardDemandForecastMessageFunnelApproval:
    """Sends records to acme.analytics.v1.FunnelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_approval_service_pb2_grpc.FunnelApprovalServiceStub(channel)

    async def forward(self, record: ForwardDemandForecastMessageRecord) -> None:
        await self.stub.GetFunnelApprovalStatus(
            analytics_v1_funnel_approval_service_pb2.GetFunnelApprovalStatusRequest(
                funnel_id=record.status,
            ),
            timeout=15,
        )


class ForwardDemandForecastMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: ForwardDemandForecastMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def forward_demand_forecast_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.DemandForecastService/DeleteDemandForecast and hands what it keeps to the sink of
    its kind.
    """
    reader = forecasting_v1_demand_forecast_service_pb2_grpc.DemandForecastServiceStub(channel)
    got = await reader.DeleteDemandForecast(
        forecasting_v1_demand_forecast_service_pb2.DeleteDemandForecastRequest(etag="live-forward-demand-forecast-message"),
        timeout=15,
    )
    row = ForwardDemandForecastMessageRecord(
        message=got.result.message,
        status=got.result.status,
    )
    await deliver_forward_demand_forecast_message(channel, "admission", row)


async def deliver_forward_demand_forecast_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: ForwardDemandForecastMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: ForwardDemandForecastMessageDestination
    match kind:
        case "customer-validation":
            sink = ForwardDemandForecastMessageCustomerValidation(channel)
        case "admission":
            sink = ForwardDemandForecastMessageAdmission(channel)
        case "data-share-notification":
            sink = ForwardDemandForecastMessageDataShareNotification(channel)
        case "funnel-approval":
            sink = ForwardDemandForecastMessageFunnelApproval(channel)
        case _:
            sink = ForwardDemandForecastMessageLogOnly()
    await sink.forward(record)
