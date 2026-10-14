"""Route yard calculation name: reads acme.yards.v1.YardCalculationService/ExplainYardCalculation and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_lifecycle_service_pb2 as analytics_v1_cohort_lifecycle_service_pb2
from acme.analytics.v1 import cohort_lifecycle_service_pb2_grpc as analytics_v1_cohort_lifecycle_service_pb2_grpc
from acme.analytics.v1 import funnel_validation_service_pb2 as analytics_v1_funnel_validation_service_pb2
from acme.analytics.v1 import funnel_validation_service_pb2_grpc as analytics_v1_funnel_validation_service_pb2_grpc
from acme.featureflags.v1 import feature_flag_query_service_pb2 as featureflags_v1_feature_flag_query_service_pb2
from acme.featureflags.v1 import (
    feature_flag_query_service_pb2_grpc as featureflags_v1_feature_flag_query_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_reporting_service_pb2 as pipelines_v1_pipeline_step_reporting_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_reporting_service_pb2_grpc as pipelines_v1_pipeline_step_reporting_service_pb2_grpc,
)
from acme.yards.v1 import yard_calculation_service_pb2 as yards_v1_yard_calculation_service_pb2
from acme.yards.v1 import yard_calculation_service_pb2_grpc as yards_v1_yard_calculation_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RouteYardCalculationNameRecord:
    """What route_yard_calculation_name keeps of each ExplainYardCalculation response."""

    name: str
    yard_id: str
    code: str
    correlation_id: str


class RouteYardCalculationNameDestination(Protocol):
    """Where route_yard_calculation_name hands each record."""

    async def apply(self, record: RouteYardCalculationNameRecord) -> None: ...


class RouteYardCalculationNameCohortLifecycle:
    """Passes records to acme.analytics.v1.CohortLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_lifecycle_service_pb2_grpc.CohortLifecycleServiceStub(channel)

    @retry_transient
    async def apply(self, record: RouteYardCalculationNameRecord) -> None:
        await self.stub.GetCohortLifecycle(
            analytics_v1_cohort_lifecycle_service_pb2.GetCohortLifecycleRequest(
                cohort_id=record.yard_id,
            ),
            timeout=10,
        )


class RouteYardCalculationNameFeatureFlagQuery:
    """Writes records to acme.featureflags.v1.FeatureFlagQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featureflags_v1_feature_flag_query_service_pb2_grpc.FeatureFlagQueryServiceStub(channel)

    @retry_transient
    async def apply(self, record: RouteYardCalculationNameRecord) -> None:
        await self.stub.SuggestFeatureFlags(
            featureflags_v1_feature_flag_query_service_pb2.SuggestFeatureFlagsRequest(
                filter=featureflags_v1_feature_flag_query_service_pb2.SuggestFeatureFlagsRequest.Filter(
                    query=record.correlation_id,
                    owner_id=record.name,
                    region=record.code,
                ),
            ),
            timeout=10,
        )


class RouteYardCalculationNamePipelineStepReporting:
    """Passes records to acme.pipelines.v1.PipelineStepReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_reporting_service_pb2_grpc.PipelineStepReportingServiceStub(channel)

    @retry_transient
    async def apply(self, record: RouteYardCalculationNameRecord) -> None:
        await self.stub.GeneratePipelineStepReport(
            pipelines_v1_pipeline_step_reporting_service_pb2.GeneratePipelineStepReportRequest(
                reason=record.correlation_id,
            ),
            timeout=10,
        )


class RouteYardCalculationNameFunnelValidation:
    """Writes records to acme.analytics.v1.FunnelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_validation_service_pb2_grpc.FunnelValidationServiceStub(channel)

    async def apply(self, record: RouteYardCalculationNameRecord) -> None:
        await self.stub.GetFunnelRules(
            analytics_v1_funnel_validation_service_pb2.GetFunnelRulesRequest(
                funnel_id=record.code,
            ),
            timeout=10,
        )


async def route_yard_calculation_name(channel: grpc.aio.Channel) -> None:
    """Reads acme.yards.v1.YardCalculationService/ExplainYardCalculation and hands what it keeps to the sink of its
    kind.
    """
    origin = yards_v1_yard_calculation_service_pb2_grpc.YardCalculationServiceStub(channel)
    response = await origin.ExplainYardCalculation(
        yards_v1_yard_calculation_service_pb2.ExplainYardCalculationRequest(reason="primary-route-yard-calculation-name"),
        timeout=10,
    )
    record = RouteYardCalculationNameRecord(
        name=response.yard.name,
        yard_id=response.yard.yard_id,
        code=normalize(response.yard.code),
        correlation_id=response.result.correlation_id,
    )
    sinks: dict[str, RouteYardCalculationNameDestination] = {
        "cohort-lifecycle": RouteYardCalculationNameCohortLifecycle(channel),
        "feature-flag-query": RouteYardCalculationNameFeatureFlagQuery(channel),
        "pipeline-step-reporting": RouteYardCalculationNamePipelineStepReporting(channel),
        "funnel-validation": RouteYardCalculationNameFunnelValidation(channel),
    }
    await route_route_yard_calculation_name(record, "feature-flag-query", sinks)


async def route_route_yard_calculation_name(
    record: RouteYardCalculationNameRecord,
    kind: str,
    sinks: dict[str,
    RouteYardCalculationNameDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].apply(record)
