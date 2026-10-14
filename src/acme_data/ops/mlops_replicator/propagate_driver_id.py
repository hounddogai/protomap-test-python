"""Propagate driver id: reads acme.drivers.v1.DriverQueryService/PeekDriver and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2 as customers_v1_customer_segment_approval_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2_grpc as customers_v1_customer_segment_approval_service_pb2_grpc,
)
from acme.drivers.v1 import driver_query_service_pb2 as drivers_v1_driver_query_service_pb2
from acme.drivers.v1 import driver_query_service_pb2_grpc as drivers_v1_driver_query_service_pb2_grpc
from acme.promotions.v1 import promotion_query_service_pb2 as promotions_v1_promotion_query_service_pb2
from acme.promotions.v1 import promotion_query_service_pb2_grpc as promotions_v1_promotion_query_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2 as recommendations_v1_recommendation_model_validation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_validation_service_pb2_grpc as recommendations_v1_recommendation_model_validation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateDriverIdRecord:
    """What propagate_driver_id keeps of each PeekDriver response."""

    driver_id: str
    message: str


class PropagateDriverIdDestination(Protocol):
    """Where propagate_driver_id hands each record."""

    async def forward(self, record: PropagateDriverIdRecord) -> None: ...


class PropagateDriverIdAppointmentQuery:
    """Hands records to acme.appointments.v1.AppointmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: PropagateDriverIdRecord) -> None:
        await self.stub.BrowseAppointments(
            appointments_v1_appointment_query_service_pb2.BrowseAppointmentsRequest(
                filter=appointments_v1_appointment_query_service_pb2.BrowseAppointmentsRequest.Filter(
                    owner_id=record.message,
                    query=record.driver_id,
                ),
            ),
            timeout=15,
        )


class PropagateDriverIdPromotionQuery:
    """Hands records to acme.promotions.v1.PromotionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = promotions_v1_promotion_query_service_pb2_grpc.PromotionQueryServiceStub(channel)

    async def forward(self, record: PropagateDriverIdRecord) -> None:
        await self.stub.LookupPromotion(
            promotions_v1_promotion_query_service_pb2.LookupPromotionRequest(
                promotion_id=record.driver_id,
            ),
            timeout=15,
        )


class PropagateDriverIdRecommendationModelValidation:
    """Passes records to acme.recommendations.v1.RecommendationModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_validation_service_pb2_grpc.RecommendationModelValidationServiceStub(
            channel,
        )

    async def forward(self, record: PropagateDriverIdRecord) -> None:
        await self.stub.ValidateRecommendationModel(
            recommendations_v1_recommendation_model_validation_service_pb2.ValidateRecommendationModelRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(name=record.driver_id),
            ),
            timeout=15,
        )


class PropagateDriverIdCustomerSegmentApproval:
    """Hands records to acme.customers.v1.CustomerSegmentApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_approval_service_pb2_grpc.CustomerSegmentApprovalServiceStub(channel)

    @retry_transient
    async def forward(self, record: PropagateDriverIdRecord) -> None:
        await self.stub.ListPendingCustomerSegments(
            customers_v1_customer_segment_approval_service_pb2.ListPendingCustomerSegmentsRequest(
                order_by=record.driver_id,
            ),
            timeout=15,
        )


async def propagate_driver_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.drivers.v1.DriverQueryService/PeekDriver and hands what it keeps to the sink of its kind."""
    source = drivers_v1_driver_query_service_pb2_grpc.DriverQueryServiceStub(channel)
    response = await source.PeekDriver(
        drivers_v1_driver_query_service_pb2.PeekDriverRequest(driver_id="current-propagate-driver-id"),
        timeout=15,
    )
    record = PropagateDriverIdRecord(
        driver_id=response.driver.driver_id,
        message=response.result.message,
    )
    sinks: dict[str, PropagateDriverIdDestination] = {
        "appointment-query": PropagateDriverIdAppointmentQuery(channel),
        "promotion-query": PropagateDriverIdPromotionQuery(channel),
        "recommendation-model-validation": PropagateDriverIdRecommendationModelValidation(channel),
        "customer-segment-approval": PropagateDriverIdCustomerSegmentApproval(channel),
    }
    await route_propagate_driver_id(record, "promotion-query", sinks)


async def route_propagate_driver_id(
    record: PropagateDriverIdRecord,
    kind: str,
    sinks: dict[str,
    PropagateDriverIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
