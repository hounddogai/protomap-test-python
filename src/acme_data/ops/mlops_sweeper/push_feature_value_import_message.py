"""Push feature value import message: reads acme.featurestore.v1.FeatureValueImportService/CancelFeatureValueImport
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.certificates.v1 import (
    certificate_calculation_service_pb2 as certificates_v1_certificate_calculation_service_pb2,
)
from acme.certificates.v1 import (
    certificate_calculation_service_pb2_grpc as certificates_v1_certificate_calculation_service_pb2_grpc,
)
from acme.certificates.v1 import certificates_pb2 as certificates_v1_certificates_pb2
from acme.featurestore.v1 import feature_value_import_service_pb2 as featurestore_v1_feature_value_import_service_pb2
from acme.featurestore.v1 import (
    feature_value_import_service_pb2_grpc as featurestore_v1_feature_value_import_service_pb2_grpc,
)
from acme.fulfillment.v1 import fulfillment_query_service_pb2 as fulfillment_v1_fulfillment_query_service_pb2
from acme.fulfillment.v1 import fulfillment_query_service_pb2_grpc as fulfillment_v1_fulfillment_query_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2 as recommendations_v1_recommendation_model_calculation_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_calculation_service_pb2_grpc as recommendations_v1_recommendation_model_calculation_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PushFeatureValueImportMessageRecord:
    """What push_feature_value_import_message keeps of each CancelFeatureValueImport response."""

    message: str
    kind: str
    status: str


class PushFeatureValueImportMessageWriter(Protocol):
    """Where push_feature_value_import_message hands each record."""

    async def write(self, record: PushFeatureValueImportMessageRecord) -> None: ...


class PushFeatureValueImportMessageCertificateCalculation:
    """Passes records to acme.certificates.v1.CertificateCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = certificates_v1_certificate_calculation_service_pb2_grpc.CertificateCalculationServiceStub(channel)

    async def write(self, record: PushFeatureValueImportMessageRecord) -> None:
        await self.stub.CompareCertificateOptions(
            certificates_v1_certificate_calculation_service_pb2.CompareCertificateOptionsRequest(
                certificate=certificates_v1_certificates_pb2.Certificate(number=record.message),
                details=certificates_v1_certificate_calculation_service_pb2.CompareCertificateOptionsRequest.Details(
                    currency_code=record.status,
                ),
            ),
            timeout=30,
        )


class PushFeatureValueImportMessageRecommendationModelCalculation:
    """Writes records to acme.recommendations.v1.RecommendationModelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_calculation_service_pb2_grpc.RecommendationModelCalculationServiceStub(
            channel,
        )

    async def write(self, record: PushFeatureValueImportMessageRecord) -> None:
        await self.stub.EstimateRecommendationModel(
            recommendations_v1_recommendation_model_calculation_service_pb2.EstimateRecommendationModelRequest(
                recommendation_model=recommendations_v1_recommendations_pb2.RecommendationModel(name=record.kind),
                details=recommendations_v1_recommendation_model_calculation_service_pb2.EstimateRecommendationModelRequest.Details(
                    currency_code=record.message,
                ),
                recommendation_model_id=record.status,
            ),
            timeout=30,
        )


class PushFeatureValueImportMessageFulfillmentQuery:
    """Passes records to acme.fulfillment.v1.FulfillmentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fulfillment_v1_fulfillment_query_service_pb2_grpc.FulfillmentQueryServiceStub(channel)

    async def write(self, record: PushFeatureValueImportMessageRecord) -> None:
        await self.stub.FindFulfillments(
            fulfillment_v1_fulfillment_query_service_pb2.FindFulfillmentsRequest(
                filter=fulfillment_v1_fulfillment_query_service_pb2.FindFulfillmentsRequest.Filter(
                    owner_id=record.status,
                ),
            ),
            timeout=30,
        )


async def push_feature_value_import_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueImportService/CancelFeatureValueImport and hands what it keeps to the
    sink of its kind.
    """
    source = featurestore_v1_feature_value_import_service_pb2_grpc.FeatureValueImportServiceStub(channel)
    reply = await source.CancelFeatureValueImport(
        featurestore_v1_feature_value_import_service_pb2.CancelFeatureValueImportRequest(reason="live-push-feature-value-import-message"),
        timeout=30,
    )
    record = PushFeatureValueImportMessageRecord(
        message=reply.outcome.message,
        kind=normalize(reply.feature_value.kind),
        status=reply.result.status,
    )
    sinks: dict[str, PushFeatureValueImportMessageWriter] = {
        "certificate-calculation": PushFeatureValueImportMessageCertificateCalculation(channel),
        "recommendation-model-calculation": PushFeatureValueImportMessageRecommendationModelCalculation(channel),
        "fulfillment-query": PushFeatureValueImportMessageFulfillmentQuery(channel),
    }
    await route_push_feature_value_import_message(record, "recommendation-model-calculation", sinks)


async def route_push_feature_value_import_message(
    record: PushFeatureValueImportMessageRecord,
    kind: str,
    sinks: dict[str,
    PushFeatureValueImportMessageWriter],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.write(record)
