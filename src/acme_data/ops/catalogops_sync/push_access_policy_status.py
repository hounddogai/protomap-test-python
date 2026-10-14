"""Push access policy status: reads acme.authorization.v1.AccessPolicyService/CloneAccessPolicy and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.authorization.v1 import access_policy_service_pb2 as authorization_v1_access_policy_service_pb2
from acme.authorization.v1 import access_policy_service_pb2_grpc as authorization_v1_access_policy_service_pb2_grpc
from acme.fulfillment.v1 import fulfillment_query_service_pb2 as fulfillment_v1_fulfillment_query_service_pb2
from acme.fulfillment.v1 import fulfillment_query_service_pb2_grpc as fulfillment_v1_fulfillment_query_service_pb2_grpc
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2 as ratelimiting_v1_rate_limit_calculation_service_pb2,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2_grpc as ratelimiting_v1_rate_limit_calculation_service_pb2_grpc,
)
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2 as telematics_v1_telemetry_reading_calculation_service_pb2,
)
from acme.telematics.v1 import (
    telemetry_reading_calculation_service_pb2_grpc as telematics_v1_telemetry_reading_calculation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushAccessPolicyStatusRecord:
    """What push_access_policy_status keeps of each CloneAccessPolicy response."""

    status: str
    message: str


class PushAccessPolicyStatusTarget(Protocol):
    """Where push_access_policy_status hands each record."""

    async def apply(self, record: PushAccessPolicyStatusRecord) -> None: ...


class PushAccessPolicyStatusTelemetryReadingCalculation:
    """Sends records to acme.telematics.v1.TelemetryReadingCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telematics_v1_telemetry_reading_calculation_service_pb2_grpc.TelemetryReadingCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def apply(self, record: PushAccessPolicyStatusRecord) -> None:
        await self.stub.GetTelemetryReadingRates(
            telematics_v1_telemetry_reading_calculation_service_pb2.GetTelemetryReadingRatesRequest(
                telemetry_reading_id=record.message,
            ),
            timeout=10,
        )


class PushAccessPolicyStatusRateLimitCalculation:
    """Passes records to acme.ratelimiting.v1.RateLimitCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_calculation_service_pb2_grpc.RateLimitCalculationServiceStub(channel)

    async def apply(self, record: PushAccessPolicyStatusRecord) -> None:
        await self.stub.RecalculateRateLimits(
            ratelimiting_v1_rate_limit_calculation_service_pb2.RecalculateRateLimitsRequest(
                details=ratelimiting_v1_rate_limit_calculation_service_pb2.RecalculateRateLimitsRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=10,
        )


class PushAccessPolicyStatusFulfillmentQuery:
    """Sends records to acme.fulfillment.v1.FulfillmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fulfillment_v1_fulfillment_query_service_pb2_grpc.FulfillmentQueryServiceStub(channel)

    async def apply(self, record: PushAccessPolicyStatusRecord) -> None:
        await self.stub.PeekFulfillment(
            fulfillment_v1_fulfillment_query_service_pb2.PeekFulfillmentRequest(
                fulfillment_id=record.status,
            ),
            timeout=10,
        )


class PushAccessPolicyStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: PushAccessPolicyStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def push_access_policy_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.authorization.v1.AccessPolicyService/CloneAccessPolicy and hands what it keeps to the sink of its
    kind.
    """
    source = authorization_v1_access_policy_service_pb2_grpc.AccessPolicyServiceStub(channel)
    got = await source.CloneAccessPolicy(
        authorization_v1_access_policy_service_pb2.CloneAccessPolicyRequest(request_id="current-push-access-policy-status"),
        timeout=10,
    )
    entry = PushAccessPolicyStatusRecord(
        status=got.result.status,
        message=got.result.message,
    )
    await dispatch_push_access_policy_status(channel, "fulfillment-query", entry)


async def dispatch_push_access_policy_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushAccessPolicyStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = PushAccessPolicyStatusLogOnly().apply
    if kind == "telemetry-reading-calculation":
        write = PushAccessPolicyStatusTelemetryReadingCalculation(channel).apply
    elif kind == "rate-limit-calculation":
        write = PushAccessPolicyStatusRateLimitCalculation(channel).apply
    elif kind == "fulfillment-query":
        write = PushAccessPolicyStatusFulfillmentQuery(channel).apply
    await write(record)
