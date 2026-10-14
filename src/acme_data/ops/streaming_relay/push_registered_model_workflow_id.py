"""Push registered model workflow id: reads
acme.modelregistry.v1.RegisteredModelWorkflowService/CancelRegisteredModelWorkflow and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_workflow_service_pb2 as analytics_v1_funnel_workflow_service_pb2
from acme.analytics.v1 import funnel_workflow_service_pb2_grpc as analytics_v1_funnel_workflow_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.featurestore.v1 import entity_import_service_pb2 as featurestore_v1_entity_import_service_pb2
from acme.featurestore.v1 import entity_import_service_pb2_grpc as featurestore_v1_entity_import_service_pb2_grpc
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.forecasting.v1 import scenario_workflow_service_pb2 as forecasting_v1_scenario_workflow_service_pb2
from acme.forecasting.v1 import scenario_workflow_service_pb2_grpc as forecasting_v1_scenario_workflow_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2 as modelregistry_v1_registered_model_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_workflow_service_pb2_grpc as modelregistry_v1_registered_model_workflow_service_pb2_grpc,
)
from acme.reviews.v1 import product_review_service_pb2 as reviews_v1_product_review_service_pb2
from acme.reviews.v1 import product_review_service_pb2_grpc as reviews_v1_product_review_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushRegisteredModelWorkflowIdRecord:
    """What push_registered_model_workflow_id keeps of each CancelRegisteredModelWorkflow response."""

    registered_model_id: str
    message: str
    outcome_message: str
    correlation_id: str


class PushRegisteredModelWorkflowIdDestination(Protocol):
    """Where push_registered_model_workflow_id hands each record."""

    async def deliver(self, record: PushRegisteredModelWorkflowIdRecord) -> None: ...


class PushRegisteredModelWorkflowIdFunnelWorkflow:
    """Hands records to acme.analytics.v1.FunnelWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_workflow_service_pb2_grpc.FunnelWorkflowServiceStub(channel)

    @retry_transient
    async def deliver(self, record: PushRegisteredModelWorkflowIdRecord) -> None:
        await self.stub.ListFunnelWorkflows(
            analytics_v1_funnel_workflow_service_pb2.ListFunnelWorkflowsRequest(
                filter=analytics_v1_funnel_workflow_service_pb2.ListFunnelWorkflowsRequest.Filter(
                    region=record.registered_model_id,
                ),
            ),
            timeout=30,
        )


class PushRegisteredModelWorkflowIdEntityImport:
    """Passes records to acme.featurestore.v1.EntityImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_import_service_pb2_grpc.EntityImportServiceStub(channel)

    async def deliver(self, record: PushRegisteredModelWorkflowIdRecord) -> None:
        await self.stub.RetryEntityImport(
            featurestore_v1_entity_import_service_pb2.RetryEntityImportRequest(
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.correlation_id),
                entity_id=record.registered_model_id,
                reason=record.message,
            ),
            timeout=30,
        )


class PushRegisteredModelWorkflowIdScenarioWorkflow:
    """Hands records to acme.forecasting.v1.ScenarioWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_scenario_workflow_service_pb2_grpc.ScenarioWorkflowServiceStub(channel)

    async def deliver(self, record: PushRegisteredModelWorkflowIdRecord) -> None:
        await self.stub.AdvanceScenarioWorkflow(
            forecasting_v1_scenario_workflow_service_pb2.AdvanceScenarioWorkflowRequest(
                details=forecasting_v1_scenario_workflow_service_pb2.AdvanceScenarioWorkflowRequest.Details(
                    initiated_by=record.message,
                ),
                scenario=forecasting_v1_forecasting_pb2.Scenario(subject=record.registered_model_id),
                scenario_id=record.outcome_message,
            ),
            timeout=30,
        )


class PushRegisteredModelWorkflowIdProductReview:
    """Sends records to acme.reviews.v1.ProductReviewService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = reviews_v1_product_review_service_pb2_grpc.ProductReviewServiceStub(channel)

    async def deliver(self, record: PushRegisteredModelWorkflowIdRecord) -> None:
        await self.stub.ListProductReviews(
            reviews_v1_product_review_service_pb2.ListProductReviewsRequest(
                filter=reviews_v1_product_review_service_pb2.ListProductReviewsRequest.Filter(
                    query=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.registered_model_id),
            ),
            timeout=30,
        )


async def push_registered_model_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.RegisteredModelWorkflowService/CancelRegisteredModelWorkflow and hands what it
    keeps to the sink of its kind.
    """
    source = modelregistry_v1_registered_model_workflow_service_pb2_grpc.RegisteredModelWorkflowServiceStub(channel)
    response = await source.CancelRegisteredModelWorkflow(
        modelregistry_v1_registered_model_workflow_service_pb2.CancelRegisteredModelWorkflowRequest(registered_model_id="primary-push-registered-model-workflow-id"),
        timeout=30,
    )
    entry = PushRegisteredModelWorkflowIdRecord(
        registered_model_id=response.registered_model.registered_model_id,
        message=response.result.message,
        outcome_message=response.outcome.message,
        correlation_id=response.result.correlation_id,
    )
    sinks: list[PushRegisteredModelWorkflowIdDestination] = [
        PushRegisteredModelWorkflowIdFunnelWorkflow(channel),
        PushRegisteredModelWorkflowIdEntityImport(channel),
        PushRegisteredModelWorkflowIdScenarioWorkflow(channel),
        PushRegisteredModelWorkflowIdProductReview(channel),
    ]
    await sinks[2].deliver(entry)
