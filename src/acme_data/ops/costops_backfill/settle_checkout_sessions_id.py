"""Settle checkout sessions id: reads acme.checkout.v1.CheckoutSessionQueryService/CountCheckoutSessions and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.checkout.v1 import checkout_session_query_service_pb2 as checkout_v1_checkout_session_query_service_pb2
from acme.checkout.v1 import (
    checkout_session_query_service_pb2_grpc as checkout_v1_checkout_session_query_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.customers.v1 import preference_validation_service_pb2 as customers_v1_preference_validation_service_pb2
from acme.customers.v1 import (
    preference_validation_service_pb2_grpc as customers_v1_preference_validation_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2 as featurestore_v1_feature_view_reporting_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_reporting_service_pb2_grpc as featurestore_v1_feature_view_reporting_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_reporting_service_pb2 as pipelines_v1_pipeline_reporting_service_pb2
from acme.pipelines.v1 import pipeline_reporting_service_pb2_grpc as pipelines_v1_pipeline_reporting_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettleCheckoutSessionsIdRecord:
    """What settle_checkout_sessions_id keeps of each CountCheckoutSessions response."""

    correlation_id: str
    message: str
    status: str


class SettleCheckoutSessionsIdWriter(Protocol):
    """Where settle_checkout_sessions_id hands each record."""

    async def send(self, record: SettleCheckoutSessionsIdRecord) -> None: ...


class SettleCheckoutSessionsIdFeatureViewReporting:
    """Passes records to acme.featurestore.v1.FeatureViewReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_reporting_service_pb2_grpc.FeatureViewReportingServiceStub(channel)

    async def send(self, record: SettleCheckoutSessionsIdRecord) -> None:
        await self.stub.DeleteFeatureViewReport(
            featurestore_v1_feature_view_reporting_service_pb2.DeleteFeatureViewReportRequest(
                etag=record.message,
                reason=record.correlation_id,
            ),
            timeout=5,
        )


class SettleCheckoutSessionsIdPipelineReporting:
    """Hands records to acme.pipelines.v1.PipelineReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_reporting_service_pb2_grpc.PipelineReportingServiceStub(channel)

    @retry_transient
    async def send(self, record: SettleCheckoutSessionsIdRecord) -> None:
        await self.stub.SharePipelineReport(
            pipelines_v1_pipeline_reporting_service_pb2.SharePipelineReportRequest(
                details=pipelines_v1_pipeline_reporting_service_pb2.SharePipelineReportRequest.Details(
                    channel=record.message,
                ),
                reason=record.status,
            ),
            timeout=5,
        )


class SettleCheckoutSessionsIdPreferenceValidation:
    """Passes records to acme.customers.v1.PreferenceValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_validation_service_pb2_grpc.PreferenceValidationServiceStub(channel)

    async def send(self, record: SettleCheckoutSessionsIdRecord) -> None:
        await self.stub.ValidatePreference(
            customers_v1_preference_validation_service_pb2.ValidatePreferenceRequest(
                reason=record.message,
                preference=customers_v1_customers_pb2.Preference(name=record.status),
            ),
            timeout=5,
        )


async def settle_checkout_sessions_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.checkout.v1.CheckoutSessionQueryService/CountCheckoutSessions and hands what it keeps to the sink
    of its kind.
    """
    source = checkout_v1_checkout_session_query_service_pb2_grpc.CheckoutSessionQueryServiceStub(channel)
    got = await source.CountCheckoutSessions(
        checkout_v1_checkout_session_query_service_pb2.CountCheckoutSessionsRequest(order_by="live-settle-checkout-sessions-id"),
        timeout=5,
    )
    item = SettleCheckoutSessionsIdRecord(
        correlation_id=normalize(got.result.correlation_id),
        message=got.result.message,
        status=normalize(got.result.status),
    )
    sinks: dict[str, SettleCheckoutSessionsIdWriter] = {
        "feature-view-reporting": SettleCheckoutSessionsIdFeatureViewReporting(channel),
        "pipeline-reporting": SettleCheckoutSessionsIdPipelineReporting(channel),
        "preference-validation": SettleCheckoutSessionsIdPreferenceValidation(channel),
    }
    await route_settle_checkout_sessions_id(item, "preference-validation", sinks)


async def route_settle_checkout_sessions_id(
    record: SettleCheckoutSessionsIdRecord,
    kind: str,
    sinks: dict[str,
    SettleCheckoutSessionsIdWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.send(record)
