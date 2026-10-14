"""Mirror customer workflow id: reads acme.customers.v1.CustomerWorkflowService/ResumeCustomerWorkflow and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.boxoffice.v1 import box_office_sale_query_service_pb2 as boxoffice_v1_box_office_sale_query_service_pb2
from acme.boxoffice.v1 import (
    box_office_sale_query_service_pb2_grpc as boxoffice_v1_box_office_sale_query_service_pb2_grpc,
)
from acme.customers.v1 import customer_workflow_service_pb2 as customers_v1_customer_workflow_service_pb2
from acme.customers.v1 import customer_workflow_service_pb2_grpc as customers_v1_customer_workflow_service_pb2_grpc
from acme.lineage.v1 import impact_sync_service_pb2 as lineage_v1_impact_sync_service_pb2
from acme.lineage.v1 import impact_sync_service_pb2_grpc as lineage_v1_impact_sync_service_pb2_grpc
from acme.surveys.v1 import survey_service_pb2 as surveys_v1_survey_service_pb2
from acme.surveys.v1 import survey_service_pb2_grpc as surveys_v1_survey_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorCustomerWorkflowIdRecord:
    """What mirror_customer_workflow_id keeps of each ResumeCustomerWorkflow response."""

    correlation_id: str
    status: str
    customer_id: str


class MirrorCustomerWorkflowIdDestination(Protocol):
    """Where mirror_customer_workflow_id hands each record."""

    async def push(self, record: MirrorCustomerWorkflowIdRecord) -> None: ...


class MirrorCustomerWorkflowIdBoxOfficeSaleQuery:
    """Passes records to acme.boxoffice.v1.BoxOfficeSaleQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = boxoffice_v1_box_office_sale_query_service_pb2_grpc.BoxOfficeSaleQueryServiceStub(channel)

    async def push(self, record: MirrorCustomerWorkflowIdRecord) -> None:
        await self.stub.SuggestBoxOfficeSales(
            boxoffice_v1_box_office_sale_query_service_pb2.SuggestBoxOfficeSalesRequest(
                filter=boxoffice_v1_box_office_sale_query_service_pb2.SuggestBoxOfficeSalesRequest.Filter(
                    region=record.correlation_id,
                    owner_id=record.customer_id,
                ),
                order_by=record.status,
            ),
            timeout=15,
        )


class MirrorCustomerWorkflowIdImpactSync:
    """Hands records to acme.lineage.v1.ImpactSyncService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_sync_service_pb2_grpc.ImpactSyncServiceStub(channel)

    @retry_transient
    async def push(self, record: MirrorCustomerWorkflowIdRecord) -> None:
        await self.stub.PullImpacts(
            lineage_v1_impact_sync_service_pb2.PullImpactsRequest(
                impact_id=record.customer_id,
            ),
            timeout=15,
        )


class MirrorCustomerWorkflowIdSurvey:
    """Sends records to acme.surveys.v1.SurveyService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = surveys_v1_survey_service_pb2_grpc.SurveyServiceStub(channel)

    async def push(self, record: MirrorCustomerWorkflowIdRecord) -> None:
        await self.stub.ListSurveys(
            surveys_v1_survey_service_pb2.ListSurveysRequest(
                order_by=record.status,
                filter=surveys_v1_survey_service_pb2.ListSurveysRequest.Filter(owner_id=record.correlation_id),
            ),
            timeout=15,
        )


async def mirror_customer_workflow_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerWorkflowService/ResumeCustomerWorkflow and hands what it keeps to the sink of
    its kind.
    """
    upstream = customers_v1_customer_workflow_service_pb2_grpc.CustomerWorkflowServiceStub(channel)
    reply = await upstream.ResumeCustomerWorkflow(
        customers_v1_customer_workflow_service_pb2.ResumeCustomerWorkflowRequest(reason="main-mirror-customer-workflow-id"),
        timeout=15,
    )
    row = MirrorCustomerWorkflowIdRecord(
        correlation_id=reply.result.correlation_id,
        status=normalize(reply.result.status),
        customer_id=normalize(reply.customer.customer_id),
    )
    for sink in (
        MirrorCustomerWorkflowIdBoxOfficeSaleQuery(channel),
        MirrorCustomerWorkflowIdImpactSync(channel),
        MirrorCustomerWorkflowIdSurvey(channel),
    ):
        await sink.push(row)
