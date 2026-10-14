"""Mirror forecast model message: reads acme.forecasting.v1.ForecastModelQueryService/LookupForecastModel and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import data_share_notification_service_pb2 as datahub_v1_data_share_notification_service_pb2
from acme.datahub.v1 import (
    data_share_notification_service_pb2_grpc as datahub_v1_data_share_notification_service_pb2_grpc,
)
from acme.deliveries.v1 import delivery_query_service_pb2 as deliveries_v1_delivery_query_service_pb2
from acme.deliveries.v1 import delivery_query_service_pb2_grpc as deliveries_v1_delivery_query_service_pb2_grpc
from acme.forecasting.v1 import forecast_model_query_service_pb2 as forecasting_v1_forecast_model_query_service_pb2
from acme.forecasting.v1 import (
    forecast_model_query_service_pb2_grpc as forecasting_v1_forecast_model_query_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_node_service_pb2 as lineage_v1_lineage_node_service_pb2
from acme.lineage.v1 import lineage_node_service_pb2_grpc as lineage_v1_lineage_node_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_set_approval_service_pb2 as recommendations_v1_recommendation_set_approval_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_approval_service_pb2_grpc as recommendations_v1_recommendation_set_approval_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MirrorForecastModelMessageRecord:
    """What mirror_forecast_model_message keeps of each LookupForecastModel response."""

    message: str
    code: str


class MirrorForecastModelMessageSink(Protocol):
    """Where mirror_forecast_model_message hands each record."""

    async def forward(self, record: MirrorForecastModelMessageRecord) -> None: ...


class MirrorForecastModelMessageDataShareNotification:
    """Passes records to acme.datahub.v1.DataShareNotificationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_notification_service_pb2_grpc.DataShareNotificationServiceStub(channel)

    async def forward(self, record: MirrorForecastModelMessageRecord) -> None:
        await self.stub.GetDataSharePreferences(
            datahub_v1_data_share_notification_service_pb2.GetDataSharePreferencesRequest(
                data_share_id=record.code,
            ),
            timeout=30,
        )


class MirrorForecastModelMessageLineageNode:
    """Hands records to acme.lineage.v1.LineageNodeService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_service_pb2_grpc.LineageNodeServiceStub(channel)

    async def forward(self, record: MirrorForecastModelMessageRecord) -> None:
        await self.stub.ListLineageNodes(
            lineage_v1_lineage_node_service_pb2.ListLineageNodesRequest(
                filter=lineage_v1_lineage_node_service_pb2.ListLineageNodesRequest.Filter(owner_id=record.code),
                order_by=record.message,
            ),
            timeout=30,
        )


class MirrorForecastModelMessageDeliveryQuery:
    """Hands records to acme.deliveries.v1.DeliveryQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = deliveries_v1_delivery_query_service_pb2_grpc.DeliveryQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: MirrorForecastModelMessageRecord) -> None:
        await self.stub.CountDeliveries(
            deliveries_v1_delivery_query_service_pb2.CountDeliveriesRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=30,
        )


class MirrorForecastModelMessageRecommendationSetApproval:
    """Hands records to acme.recommendations.v1.RecommendationSetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_approval_service_pb2_grpc.RecommendationSetApprovalServiceStub(
            channel,
        )

    async def forward(self, record: MirrorForecastModelMessageRecord) -> None:
        await self.stub.ListPendingRecommendationSets(
            recommendations_v1_recommendation_set_approval_service_pb2.ListPendingRecommendationSetsRequest(
                filter=recommendations_v1_recommendation_set_approval_service_pb2.ListPendingRecommendationSetsRequest.Filter(
                    region=record.code,
                ),
            ),
            timeout=30,
        )


class MirrorForecastModelMessageLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: MirrorForecastModelMessageRecord) -> None:
        log.info("no sink for record %s", record.message)


async def mirror_forecast_model_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.forecasting.v1.ForecastModelQueryService/LookupForecastModel and hands what it keeps to the sink
    of its kind.
    """
    source = forecasting_v1_forecast_model_query_service_pb2_grpc.ForecastModelQueryServiceStub(channel)
    found = await source.LookupForecastModel(
        forecasting_v1_forecast_model_query_service_pb2.LookupForecastModelRequest(forecast_model_id="main-mirror-forecast-model-message"),
        timeout=30,
    )
    entry = MirrorForecastModelMessageRecord(
        message=normalize(found.result.message),
        code=found.forecast_model.code,
    )
    await deliver_mirror_forecast_model_message(channel, "recommendation-set-approval", entry)


async def deliver_mirror_forecast_model_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: MirrorForecastModelMessageRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: MirrorForecastModelMessageSink = MirrorForecastModelMessageLogOnly()
    if kind == "data-share-notification":
        sink = MirrorForecastModelMessageDataShareNotification(channel)
    elif kind == "lineage-node":
        sink = MirrorForecastModelMessageLineageNode(channel)
    elif kind == "delivery-query":
        sink = MirrorForecastModelMessageDeliveryQuery(channel)
    elif kind == "recommendation-set-approval":
        sink = MirrorForecastModelMessageRecommendationSetApproval(channel)
    await sink.forward(record)
