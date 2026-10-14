"""Push metric series id: reads acme.metrics.v1.MetricSeriesQueryService/PeekMetricSeries and hands what it keeps to
the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.campaigns.v1 import marketing_campaign_query_service_pb2 as campaigns_v1_marketing_campaign_query_service_pb2
from acme.campaigns.v1 import (
    marketing_campaign_query_service_pb2_grpc as campaigns_v1_marketing_campaign_query_service_pb2_grpc,
)
from acme.careplans.v1 import care_plan_calculation_service_pb2 as careplans_v1_care_plan_calculation_service_pb2
from acme.careplans.v1 import (
    care_plan_calculation_service_pb2_grpc as careplans_v1_care_plan_calculation_service_pb2_grpc,
)
from acme.careplans.v1 import careplans_pb2 as careplans_v1_careplans_pb2
from acme.drivers.v1 import driver_calculation_service_pb2 as drivers_v1_driver_calculation_service_pb2
from acme.drivers.v1 import driver_calculation_service_pb2_grpc as drivers_v1_driver_calculation_service_pb2_grpc
from acme.metrics.v1 import metric_series_query_service_pb2 as metrics_v1_metric_series_query_service_pb2
from acme.metrics.v1 import metric_series_query_service_pb2_grpc as metrics_v1_metric_series_query_service_pb2_grpc
from acme.search.v1 import search_index_validation_service_pb2 as search_v1_search_index_validation_service_pb2
from acme.search.v1 import (
    search_index_validation_service_pb2_grpc as search_v1_search_index_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class PushMetricSeriesIdRecord:
    """What push_metric_series_id keeps of each PeekMetricSeries response."""

    metric_series_id: str
    message: str


class PushMetricSeriesIdTarget(Protocol):
    """Where push_metric_series_id hands each record."""

    async def send(self, record: PushMetricSeriesIdRecord) -> None: ...


class PushMetricSeriesIdMarketingCampaignQuery:
    """Hands records to acme.campaigns.v1.MarketingCampaignQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = campaigns_v1_marketing_campaign_query_service_pb2_grpc.MarketingCampaignQueryServiceStub(channel)

    async def send(self, record: PushMetricSeriesIdRecord) -> None:
        await self.stub.FindMarketingCampaigns(
            campaigns_v1_marketing_campaign_query_service_pb2.FindMarketingCampaignsRequest(
                order_by=record.metric_series_id,
            ),
            timeout=30,
        )


class PushMetricSeriesIdSearchIndexValidation:
    """Writes records to acme.search.v1.SearchIndexValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = search_v1_search_index_validation_service_pb2_grpc.SearchIndexValidationServiceStub(channel)

    async def send(self, record: PushMetricSeriesIdRecord) -> None:
        await self.stub.ScoreSearchIndex(
            search_v1_search_index_validation_service_pb2.ScoreSearchIndexRequest(
                details=search_v1_search_index_validation_service_pb2.ScoreSearchIndexRequest.Details(
                    currency_code=record.metric_series_id,
                ),
            ),
            timeout=30,
        )


class PushMetricSeriesIdCarePlanCalculation:
    """Passes records to acme.careplans.v1.CarePlanCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_calculation_service_pb2_grpc.CarePlanCalculationServiceStub(channel)

    async def send(self, record: PushMetricSeriesIdRecord) -> None:
        await self.stub.ExplainCarePlanCalculation(
            careplans_v1_care_plan_calculation_service_pb2.ExplainCarePlanCalculationRequest(
                reason=record.metric_series_id,
                care_plan=careplans_v1_careplans_pb2.CarePlan(number=record.message),
            ),
            timeout=30,
        )


class PushMetricSeriesIdDriverCalculation:
    """Writes records to acme.drivers.v1.DriverCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = drivers_v1_driver_calculation_service_pb2_grpc.DriverCalculationServiceStub(channel)

    async def send(self, record: PushMetricSeriesIdRecord) -> None:
        await self.stub.EstimateDriver(
            drivers_v1_driver_calculation_service_pb2.EstimateDriverRequest(
                reason=record.message,
                driver_id=record.metric_series_id,
            ),
            timeout=30,
        )


async def push_metric_series_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.MetricSeriesQueryService/PeekMetricSeries and hands what it keeps to the sink of its
    kind.
    """
    upstream = metrics_v1_metric_series_query_service_pb2_grpc.MetricSeriesQueryServiceStub(channel)
    found = await upstream.PeekMetricSeries(
        metrics_v1_metric_series_query_service_pb2.PeekMetricSeriesRequest(metric_series_id="primary-push-metric-series-id"),
        timeout=30,
    )
    item = PushMetricSeriesIdRecord(
        metric_series_id=normalize(found.metric_series.metric_series_id),
        message=found.result.message,
    )
    sinks: dict[str, PushMetricSeriesIdTarget] = {
        "marketing-campaign-query": PushMetricSeriesIdMarketingCampaignQuery(channel),
        "search-index-validation": PushMetricSeriesIdSearchIndexValidation(channel),
        "care-plan-calculation": PushMetricSeriesIdCarePlanCalculation(channel),
        "driver-calculation": PushMetricSeriesIdDriverCalculation(channel),
    }
    await route_push_metric_series_id(item, "marketing-campaign-query", sinks)


async def route_push_metric_series_id(
    record: PushMetricSeriesIdRecord,
    kind: str,
    sinks: dict[str,
    PushMetricSeriesIdTarget],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].send(record)
