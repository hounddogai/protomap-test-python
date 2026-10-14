"""Route care plan rates status: reads acme.careplans.v1.CarePlanCalculationService/GetCarePlanRates and hands what
it keeps to acme.fulfillment.v1.FulfillmentQueryService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.careplans.v1 import care_plan_calculation_service_pb2 as careplans_v1_care_plan_calculation_service_pb2
from acme.careplans.v1 import (
    care_plan_calculation_service_pb2_grpc as careplans_v1_care_plan_calculation_service_pb2_grpc,
)
from acme.fulfillment.v1 import fulfillment_query_service_pb2 as fulfillment_v1_fulfillment_query_service_pb2
from acme.fulfillment.v1 import fulfillment_query_service_pb2_grpc as fulfillment_v1_fulfillment_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RouteCarePlanRatesStatusRecord:
    """What route_care_plan_rates_status keeps of each GetCarePlanRates response."""

    status: str
    care_plan_id: str
    message: str
    notes: str


class RouteCarePlanRatesStatusFulfillmentQuery:
    """Sends records to acme.fulfillment.v1.FulfillmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fulfillment_v1_fulfillment_query_service_pb2_grpc.FulfillmentQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: RouteCarePlanRatesStatusRecord) -> None:
        await self.stub.SummarizeFulfillments(
            fulfillment_v1_fulfillment_query_service_pb2.SummarizeFulfillmentsRequest(
                fulfillment_id=record.notes,
                details=fulfillment_v1_fulfillment_query_service_pb2.SummarizeFulfillmentsRequest.Details(
                    cron=record.status,
                ),
            ),
            timeout=15,
        )


async def route_care_plan_rates_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.careplans.v1.CarePlanCalculationService/GetCarePlanRates and hands what it keeps to
    acme.fulfillment.v1.FulfillmentQueryService.
    """
    reader = careplans_v1_care_plan_calculation_service_pb2_grpc.CarePlanCalculationServiceStub(channel)
    response = await reader.GetCarePlanRates(
        careplans_v1_care_plan_calculation_service_pb2.GetCarePlanRatesRequest(care_plan_id="default-route-care-plan-rates-status"),
        timeout=15,
    )
    row = RouteCarePlanRatesStatusRecord(
        status=normalize(response.result.status),
        care_plan_id=response.care_plan.care_plan_id,
        message=response.result.message,
        notes=normalize(response.care_plan.notes),
    )
    await RouteCarePlanRatesStatusFulfillmentQuery(channel).deliver(row)
