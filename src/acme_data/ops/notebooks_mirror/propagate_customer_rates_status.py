"""Propagate customer rates status: reads acme.customers.v1.CustomerCalculationService/GetCustomerRates and hands
what it keeps to acme.featurestore.v1.FeatureValueReportingService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.customers.v1 import customer_calculation_service_pb2 as customers_v1_customer_calculation_service_pb2
from acme.customers.v1 import (
    customer_calculation_service_pb2_grpc as customers_v1_customer_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_value_reporting_service_pb2 as featurestore_v1_feature_value_reporting_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_reporting_service_pb2_grpc as featurestore_v1_feature_value_reporting_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateCustomerRatesStatusRecord:
    """What propagate_customer_rates_status keeps of each GetCustomerRates response."""

    status: str
    correlation_id: str
    message: str
    customer_id: str


class PropagateCustomerRatesStatusFeatureValueReporting:
    """Sends records to acme.featurestore.v1.FeatureValueReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_reporting_service_pb2_grpc.FeatureValueReportingServiceStub(channel)

    @retry_transient
    async def apply(self, record: PropagateCustomerRatesStatusRecord) -> None:
        await self.stub.ListFeatureValueReports(
            featurestore_v1_feature_value_reporting_service_pb2.ListFeatureValueReportsRequest(
                filter=featurestore_v1_feature_value_reporting_service_pb2.ListFeatureValueReportsRequest.Filter(
                    region=record.status,
                    owner_id=record.correlation_id,
                ),
                order_by=record.message,
            ),
            timeout=15,
        )


async def propagate_customer_rates_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerCalculationService/GetCustomerRates and hands what it keeps to
    acme.featurestore.v1.FeatureValueReportingService.
    """
    upstream = customers_v1_customer_calculation_service_pb2_grpc.CustomerCalculationServiceStub(channel)
    reply = await upstream.GetCustomerRates(
        customers_v1_customer_calculation_service_pb2.GetCustomerRatesRequest(customer_id="current-propagate-customer-rates-status"),
        timeout=15,
    )
    row = PropagateCustomerRatesStatusRecord(
        status=reply.result.status,
        correlation_id=normalize(reply.result.correlation_id),
        message=reply.result.message,
        customer_id=reply.customer.customer_id,
    )
    await PropagateCustomerRatesStatusFeatureValueReporting(channel).apply(row)
