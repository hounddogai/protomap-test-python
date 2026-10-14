"""Carry notebook report id: reads acme.datahub.v1.NotebookReportingService/DeleteNotebookReport and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.authorization.v1 import access_policy_query_service_pb2 as authorization_v1_access_policy_query_service_pb2
from acme.authorization.v1 import (
    access_policy_query_service_pb2_grpc as authorization_v1_access_policy_query_service_pb2_grpc,
)
from acme.datahub.v1 import notebook_reporting_service_pb2 as datahub_v1_notebook_reporting_service_pb2
from acme.datahub.v1 import notebook_reporting_service_pb2_grpc as datahub_v1_notebook_reporting_service_pb2_grpc
from acme.recommendations.v1 import (
    recommendation_set_query_service_pb2 as recommendations_v1_recommendation_set_query_service_pb2,
)
from acme.recommendations.v1 import (
    recommendation_set_query_service_pb2_grpc as recommendations_v1_recommendation_set_query_service_pb2_grpc,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryNotebookReportIdRecord:
    """What carry_notebook_report_id keeps of each DeleteNotebookReport response."""

    correlation_id: str
    status: str
    message: str


class CarryNotebookReportIdDestination(Protocol):
    """Where carry_notebook_report_id hands each record."""

    async def forward(self, record: CarryNotebookReportIdRecord) -> None: ...


class CarryNotebookReportIdRecommendationSetQuery:
    """Sends records to acme.recommendations.v1.RecommendationSetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_recommendation_set_query_service_pb2_grpc.RecommendationSetQueryServiceStub(
            channel,
        )

    async def forward(self, record: CarryNotebookReportIdRecord) -> None:
        await self.stub.BrowseRecommendationSets(
            recommendations_v1_recommendation_set_query_service_pb2.BrowseRecommendationSetsRequest(
                filter=recommendations_v1_recommendation_set_query_service_pb2.BrowseRecommendationSetsRequest.Filter(
                    region=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class CarryNotebookReportIdAccessPolicyQuery:
    """Hands records to acme.authorization.v1.AccessPolicyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = authorization_v1_access_policy_query_service_pb2_grpc.AccessPolicyQueryServiceStub(channel)

    async def forward(self, record: CarryNotebookReportIdRecord) -> None:
        await self.stub.LookupAccessPolicy(
            authorization_v1_access_policy_query_service_pb2.LookupAccessPolicyRequest(
                access_policy_id=record.correlation_id,
            ),
            timeout=30,
        )


class CarryNotebookReportIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: CarryNotebookReportIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def carry_notebook_report_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datahub.v1.NotebookReportingService/DeleteNotebookReport and hands what it keeps to the sink of
    its kind.
    """
    origin = datahub_v1_notebook_reporting_service_pb2_grpc.NotebookReportingServiceStub(channel)
    got = await origin.DeleteNotebookReport(
        datahub_v1_notebook_reporting_service_pb2.DeleteNotebookReportRequest(reason="default-carry-notebook-report-id"),
        timeout=30,
    )
    record = CarryNotebookReportIdRecord(
        correlation_id=got.result.correlation_id,
        status=got.result.status,
        message=got.result.message,
    )
    await deliver_carry_notebook_report_id(channel, "recommendation-set-query", record)


async def deliver_carry_notebook_report_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryNotebookReportIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: CarryNotebookReportIdDestination = CarryNotebookReportIdLogOnly()
    if kind == "recommendation-set-query":
        sink = CarryNotebookReportIdRecommendationSetQuery(channel)
    elif kind == "access-policy-query":
        sink = CarryNotebookReportIdAccessPolicyQuery(channel)
    await sink.forward(record)
