"""Mirror customer decision status: reads acme.customers.v1.CustomerValidationService/ExplainCustomerDecision and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import anomaly_service_pb2 as anomalies_v1_anomaly_service_pb2
from acme.anomalies.v1 import anomaly_service_pb2_grpc as anomalies_v1_anomaly_service_pb2_grpc
from acme.assets.v1 import fixed_asset_service_pb2 as assets_v1_fixed_asset_service_pb2
from acme.assets.v1 import fixed_asset_service_pb2_grpc as assets_v1_fixed_asset_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import customer_validation_service_pb2 as customers_v1_customer_validation_service_pb2
from acme.customers.v1 import customer_validation_service_pb2_grpc as customers_v1_customer_validation_service_pb2_grpc
from acme.documents.v1 import document_query_service_pb2 as documents_v1_document_query_service_pb2
from acme.documents.v1 import document_query_service_pb2_grpc as documents_v1_document_query_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_model_approval_service_pb2 as recommendations_v1_recommendation_model_approval_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_model_approval_service_pb2_grpc as recommendations_v1_recommendation_model_approval_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorCustomerDecisionStatusRecord:
    """What mirror_customer_decision_status keeps of each ExplainCustomerDecision response."""

    status: str
    customer_id: str
    result_status: str


class MirrorCustomerDecisionStatusDestination(Protocol):
    """Where mirror_customer_decision_status hands each record."""

    async def write(self, record: MirrorCustomerDecisionStatusRecord) -> None: ...


class MirrorCustomerDecisionStatusRecommendationModelApproval:
    """Sends records to acme.recommendations.v1.RecommendationModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_model_approval_service_pb2_grpc.RecommendationModelApprovalServiceStub(
            channel,
        )

    async def write(self, record: MirrorCustomerDecisionStatusRecord) -> None:
        await self.stub.CommentRecommendationModelApproval(
            recommendations_v1_recommendation_model_approval_service_pb2.CommentRecommendationModelApprovalRequest(
                recommendation_model_id=record.status,
                reason=record.customer_id,
            ),
            timeout=15,
        )


class MirrorCustomerDecisionStatusFixedAsset:
    """Sends records to acme.assets.v1.FixedAssetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = assets_v1_fixed_asset_service_pb2_grpc.FixedAssetServiceStub(channel)

    async def write(self, record: MirrorCustomerDecisionStatusRecord) -> None:
        await self.stub.ListFixedAssets(
            assets_v1_fixed_asset_service_pb2.ListFixedAssetsRequest(
                filter=assets_v1_fixed_asset_service_pb2.ListFixedAssetsRequest.Filter(region=record.result_status),
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
            ),
            timeout=15,
        )


class MirrorCustomerDecisionStatusAnomaly:
    """Sends records to acme.anomalies.v1.AnomalyService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_service_pb2_grpc.AnomalyServiceStub(channel)

    @retry_transient
    async def write(self, record: MirrorCustomerDecisionStatusRecord) -> None:
        await self.stub.UpdateAnomaly(
            anomalies_v1_anomaly_service_pb2.UpdateAnomalyRequest(
                anomaly=anomalies_v1_anomalies_pb2.Anomaly(anomaly_id=record.customer_id, subject=record.status),
            ),
            timeout=15,
        )


class MirrorCustomerDecisionStatusDocumentQuery:
    """Sends records to acme.documents.v1.DocumentQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = documents_v1_document_query_service_pb2_grpc.DocumentQueryServiceStub(channel)

    @retry_transient
    async def write(self, record: MirrorCustomerDecisionStatusRecord) -> None:
        await self.stub.CountDocuments(
            documents_v1_document_query_service_pb2.CountDocumentsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.customer_id),
                filter=documents_v1_document_query_service_pb2.CountDocumentsRequest.Filter(
                    owner_id=record.result_status,
                ),
                order_by=record.status,
            ),
            timeout=15,
        )


async def mirror_customer_decision_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerValidationService/ExplainCustomerDecision and hands what it keeps to the sink
    of its kind.
    """
    reader = customers_v1_customer_validation_service_pb2_grpc.CustomerValidationServiceStub(channel)
    reply = await reader.ExplainCustomerDecision(
        customers_v1_customer_validation_service_pb2.ExplainCustomerDecisionRequest(customer_id="default-mirror-customer-decision-status"),
        timeout=15,
    )
    entry = MirrorCustomerDecisionStatusRecord(
        status=reply.outcome.status,
        customer_id=reply.customer.customer_id,
        result_status=reply.result.status,
    )
    sinks: list[MirrorCustomerDecisionStatusDestination] = [
        MirrorCustomerDecisionStatusRecommendationModelApproval(channel),
        MirrorCustomerDecisionStatusFixedAsset(channel),
        MirrorCustomerDecisionStatusAnomaly(channel),
        MirrorCustomerDecisionStatusDocumentQuery(channel),
    ]
    await sinks[0].write(entry)
