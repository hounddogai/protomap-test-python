"""Carry product review message: reads acme.reviews.v1.ProductReviewService/CreateProductReview and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.featurestore.v1 import feature_view_query_service_pb2 as featurestore_v1_feature_view_query_service_pb2
from acme.featurestore.v1 import (
    feature_view_query_service_pb2_grpc as featurestore_v1_feature_view_query_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2 as modelregistry_v1_registered_model_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2_grpc as modelregistry_v1_registered_model_reporting_service_pb2_grpc,
)
from acme.prescriptions.v1 import prescription_service_pb2 as prescriptions_v1_prescription_service_pb2
from acme.prescriptions.v1 import prescription_service_pb2_grpc as prescriptions_v1_prescription_service_pb2_grpc
from acme.reviews.v1 import product_review_service_pb2 as reviews_v1_product_review_service_pb2
from acme.reviews.v1 import product_review_service_pb2_grpc as reviews_v1_product_review_service_pb2_grpc
from acme.treasury.v1 import cash_position_service_pb2 as treasury_v1_cash_position_service_pb2
from acme.treasury.v1 import cash_position_service_pb2_grpc as treasury_v1_cash_position_service_pb2_grpc
from acme.treasury.v1 import treasury_pb2 as treasury_v1_treasury_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryProductReviewMessageRecord:
    """What carry_product_review_message keeps of each CreateProductReview response."""

    message: str
    correlation_id: str
    product_review_id: str


class CarryProductReviewMessageSink(Protocol):
    """Where carry_product_review_message hands each record."""

    async def forward(self, record: CarryProductReviewMessageRecord) -> None: ...


class CarryProductReviewMessageCashPosition:
    """Sends records to acme.treasury.v1.CashPositionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = treasury_v1_cash_position_service_pb2_grpc.CashPositionServiceStub(channel)

    @retry_transient
    async def forward(self, record: CarryProductReviewMessageRecord) -> None:
        await self.stub.CreateCashPosition(
            treasury_v1_cash_position_service_pb2.CreateCashPositionRequest(
                cash_position=treasury_v1_treasury_pb2.CashPosition(currency_code=record.message),
                request_id=record.product_review_id,
            ),
            timeout=10,
        )


class CarryProductReviewMessageRegisteredModelReporting:
    """Hands records to acme.modelregistry.v1.RegisteredModelReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_reporting_service_pb2_grpc.RegisteredModelReportingServiceStub(
            channel,
        )

    async def forward(self, record: CarryProductReviewMessageRecord) -> None:
        await self.stub.FetchRegisteredModelReport(
            modelregistry_v1_registered_model_reporting_service_pb2.FetchRegisteredModelReportRequest(
                registered_model_id=record.message,
            ),
            timeout=10,
        )


class CarryProductReviewMessagePrescription:
    """Sends records to acme.prescriptions.v1.PrescriptionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_service_pb2_grpc.PrescriptionServiceStub(channel)

    @retry_transient
    async def forward(self, record: CarryProductReviewMessageRecord) -> None:
        await self.stub.GetPrescription(
            prescriptions_v1_prescription_service_pb2.GetPrescriptionRequest(
                prescription_id=record.correlation_id,
            ),
            timeout=10,
        )


class CarryProductReviewMessageFeatureViewQuery:
    """Writes records to acme.featurestore.v1.FeatureViewQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_query_service_pb2_grpc.FeatureViewQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: CarryProductReviewMessageRecord) -> None:
        await self.stub.LookupFeatureView(
            featurestore_v1_feature_view_query_service_pb2.LookupFeatureViewRequest(
                feature_view_id=record.message,
            ),
            timeout=10,
        )


async def carry_product_review_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.reviews.v1.ProductReviewService/CreateProductReview and hands what it keeps to the sink of its
    kind.
    """
    reader = reviews_v1_product_review_service_pb2_grpc.ProductReviewServiceStub(channel)
    reply = await reader.CreateProductReview(
        reviews_v1_product_review_service_pb2.CreateProductReviewRequest(request_id="primary-carry-product-review-message"),
        timeout=10,
    )
    record = CarryProductReviewMessageRecord(
        message=normalize(reply.result.message),
        correlation_id=normalize(reply.result.correlation_id),
        product_review_id=reply.product_review.product_review_id,
    )
    await act_on_carry_product_review_message(channel, "prescription", record)


async def act_on_carry_product_review_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryProductReviewMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "cash-position": lambda: CarryProductReviewMessageCashPosition(channel).forward(record),
        "registered-model-reporting": lambda: CarryProductReviewMessageRegisteredModelReporting(channel).forward(record),
        "prescription": lambda: CarryProductReviewMessagePrescription(channel).forward(record),
        "feature-view-query": lambda: CarryProductReviewMessageFeatureViewQuery(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
