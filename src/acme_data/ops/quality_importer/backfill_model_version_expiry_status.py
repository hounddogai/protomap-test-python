"""Backfill model version expiry status: reads
acme.modelregistry.v1.ModelVersionLifecycleService/ScheduleModelVersionExpiry and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import customer_service_pb2 as customers_v1_customer_service_pb2
from acme.customers.v1 import customer_service_pb2_grpc as customers_v1_customer_service_pb2_grpc
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.forms.v1 import form_query_service_pb2 as forms_v1_form_query_service_pb2
from acme.forms.v1 import form_query_service_pb2_grpc as forms_v1_form_query_service_pb2_grpc
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2 as modelregistry_v1_model_version_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2_grpc as modelregistry_v1_model_version_lifecycle_service_pb2_grpc,
)
from acme.performers.v1 import performer_query_service_pb2 as performers_v1_performer_query_service_pb2
from acme.performers.v1 import performer_query_service_pb2_grpc as performers_v1_performer_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class BackfillModelVersionExpiryStatusRecord:
    """What backfill_model_version_expiry_status keeps of each ScheduleModelVersionExpiry response."""

    status: str
    model_version_id: str
    source: str
    result_status: str


class BackfillModelVersionExpiryStatusSink(Protocol):
    """Where backfill_model_version_expiry_status hands each record."""

    async def forward(self, record: BackfillModelVersionExpiryStatusRecord) -> None: ...


class BackfillModelVersionExpiryStatusCustomer:
    """Sends records to acme.customers.v1.CustomerService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_service_pb2_grpc.CustomerServiceStub(channel)

    async def forward(self, record: BackfillModelVersionExpiryStatusRecord) -> None:
        await self.stub.CloneCustomer(
            customers_v1_customer_service_pb2.CloneCustomerRequest(
                customer=customers_v1_customers_pb2.Customer(customer_id=record.result_status),
            ),
            timeout=5,
        )


class BackfillModelVersionExpiryStatusFormQuery:
    """Writes records to acme.forms.v1.FormQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forms_v1_form_query_service_pb2_grpc.FormQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: BackfillModelVersionExpiryStatusRecord) -> None:
        await self.stub.SuggestForms(
            forms_v1_form_query_service_pb2.SuggestFormsRequest(
                order_by=record.result_status,
            ),
            timeout=5,
        )


class BackfillModelVersionExpiryStatusPerformerQuery:
    """Writes records to acme.performers.v1.PerformerQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = performers_v1_performer_query_service_pb2_grpc.PerformerQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: BackfillModelVersionExpiryStatusRecord) -> None:
        await self.stub.BrowsePerformers(
            performers_v1_performer_query_service_pb2.BrowsePerformersRequest(
                filter=performers_v1_performer_query_service_pb2.BrowsePerformersRequest.Filter(
                    region=record.source,
                    query=record.result_status,
                ),
                order_by=record.status,
            ),
            timeout=5,
        )


async def backfill_model_version_expiry_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionLifecycleService/ScheduleModelVersionExpiry and hands what it keeps
    to the sink of its kind.
    """
    source = modelregistry_v1_model_version_lifecycle_service_pb2_grpc.ModelVersionLifecycleServiceStub(channel)
    found = await source.ScheduleModelVersionExpiry(
        modelregistry_v1_model_version_lifecycle_service_pb2.ScheduleModelVersionExpiryRequest(model_version_id="primary-backfill-model-version-expiry-status"),
        timeout=5,
    )
    row = BackfillModelVersionExpiryStatusRecord(
        status=normalize(found.outcome.status),
        model_version_id=found.model_version.model_version_id,
        source=found.model_version.source,
        result_status=found.result.status,
    )
    sinks: dict[str, BackfillModelVersionExpiryStatusSink] = {
        "customer": BackfillModelVersionExpiryStatusCustomer(channel),
        "form-query": BackfillModelVersionExpiryStatusFormQuery(channel),
        "performer-query": BackfillModelVersionExpiryStatusPerformerQuery(channel),
    }
    await route_backfill_model_version_expiry_status(row, "performer-query", sinks)


async def route_backfill_model_version_expiry_status(
    record: BackfillModelVersionExpiryStatusRecord,
    kind: str,
    sinks: dict[str,
    BackfillModelVersionExpiryStatusSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].forward(record)
