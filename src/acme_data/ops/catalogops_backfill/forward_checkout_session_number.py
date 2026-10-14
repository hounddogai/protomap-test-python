"""Forward checkout session number: reads acme.checkout.v1.CheckoutSessionService/GetCheckoutSession and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2 as analytics_v1_analytics_report_approval_service_pb2,
)
from acme.analytics.v1 import (
    analytics_report_approval_service_pb2_grpc as analytics_v1_analytics_report_approval_service_pb2_grpc,
)
from acme.checkout.v1 import checkout_session_service_pb2 as checkout_v1_checkout_session_service_pb2
from acme.checkout.v1 import checkout_session_service_pb2_grpc as checkout_v1_checkout_session_service_pb2_grpc
from acme.featurestore.v1 import feature_view_service_pb2 as featurestore_v1_feature_view_service_pb2
from acme.featurestore.v1 import feature_view_service_pb2_grpc as featurestore_v1_feature_view_service_pb2_grpc
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2 as modelregistry_v1_registered_model_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2_grpc as modelregistry_v1_registered_model_validation_service_pb2_grpc,
)
from acme.telehealth.v1 import video_visit_query_service_pb2 as telehealth_v1_video_visit_query_service_pb2
from acme.telehealth.v1 import video_visit_query_service_pb2_grpc as telehealth_v1_video_visit_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ForwardCheckoutSessionNumberRecord:
    """What forward_checkout_session_number keeps of each GetCheckoutSession response."""

    number: str
    checkout_session_id: str
    message: str
    notes: str


class ForwardCheckoutSessionNumberDestination(Protocol):
    """Where forward_checkout_session_number hands each record."""

    async def push(self, record: ForwardCheckoutSessionNumberRecord) -> None: ...


class ForwardCheckoutSessionNumberFeatureView:
    """Sends records to acme.featurestore.v1.FeatureViewService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_service_pb2_grpc.FeatureViewServiceStub(channel)

    @retry_transient
    async def push(self, record: ForwardCheckoutSessionNumberRecord) -> None:
        await self.stub.SearchFeatureViews(
            featurestore_v1_feature_view_service_pb2.SearchFeatureViewsRequest(
                filter=featurestore_v1_feature_view_service_pb2.SearchFeatureViewsRequest.Filter(
                    owner_id=record.checkout_session_id,
                ),
            ),
            timeout=15,
        )


class ForwardCheckoutSessionNumberVideoVisitQuery:
    """Hands records to acme.telehealth.v1.VideoVisitQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = telehealth_v1_video_visit_query_service_pb2_grpc.VideoVisitQueryServiceStub(channel)

    async def push(self, record: ForwardCheckoutSessionNumberRecord) -> None:
        await self.stub.CountVideoVisits(
            telehealth_v1_video_visit_query_service_pb2.CountVideoVisitsRequest(
                filter=telehealth_v1_video_visit_query_service_pb2.CountVideoVisitsRequest.Filter(
                    query=record.checkout_session_id,
                    region=record.notes,
                ),
                order_by=record.number,
            ),
            timeout=15,
        )


class ForwardCheckoutSessionNumberAnalyticsReportApproval:
    """Hands records to acme.analytics.v1.AnalyticsReportApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_analytics_report_approval_service_pb2_grpc.AnalyticsReportApprovalServiceStub(channel)

    async def push(self, record: ForwardCheckoutSessionNumberRecord) -> None:
        await self.stub.RecallAnalyticsReport(
            analytics_v1_analytics_report_approval_service_pb2.RecallAnalyticsReportRequest(
                analytics_report_id=record.notes,
                analytics_report=analytics_v1_analytics_pb2.AnalyticsReport(
                    number=record.checkout_session_id,
                    notes=record.message,
                ),
            ),
            timeout=15,
        )


class ForwardCheckoutSessionNumberRegisteredModelValidation:
    """Hands records to acme.modelregistry.v1.RegisteredModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_validation_service_pb2_grpc.RegisteredModelValidationServiceStub(
            channel,
        )

    async def push(self, record: ForwardCheckoutSessionNumberRecord) -> None:
        await self.stub.ExplainRegisteredModelDecision(
            modelregistry_v1_registered_model_validation_service_pb2.ExplainRegisteredModelDecisionRequest(
                details=modelregistry_v1_registered_model_validation_service_pb2.ExplainRegisteredModelDecisionRequest.Details(
                    locale=record.checkout_session_id,
                ),
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(name=record.number),
                registered_model_id=record.notes,
            ),
            timeout=15,
        )


async def forward_checkout_session_number(channel: grpc.aio.Channel) -> None:
    """Reads acme.checkout.v1.CheckoutSessionService/GetCheckoutSession and hands what it keeps to the sink of its
    kind.
    """
    upstream = checkout_v1_checkout_session_service_pb2_grpc.CheckoutSessionServiceStub(channel)
    response = await upstream.GetCheckoutSession(
        checkout_v1_checkout_session_service_pb2.GetCheckoutSessionRequest(checkout_session_id="nightly-forward-checkout-session-number"),
        timeout=15,
    )
    row = ForwardCheckoutSessionNumberRecord(
        number=normalize(response.checkout_session.number),
        checkout_session_id=normalize(response.checkout_session.checkout_session_id),
        message=response.result.message,
        notes=normalize(response.checkout_session.notes),
    )
    sinks: dict[str, ForwardCheckoutSessionNumberDestination] = {
        "feature-view": ForwardCheckoutSessionNumberFeatureView(channel),
        "video-visit-query": ForwardCheckoutSessionNumberVideoVisitQuery(channel),
        "analytics-report-approval": ForwardCheckoutSessionNumberAnalyticsReportApproval(channel),
        "registered-model-validation": ForwardCheckoutSessionNumberRegisteredModelValidation(channel),
    }
    for kind, sink in sinks.items():
        if kind != "feature-view":
            continue
        await sink.push(row)
