"""Replay customer segment import description: reads
acme.customers.v1.CustomerSegmentImportService/ValidateCustomerSegmentImport and hands what it keeps to the sink of
its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import customer_segment_import_service_pb2 as customers_v1_customer_segment_import_service_pb2
from acme.customers.v1 import (
    customer_segment_import_service_pb2_grpc as customers_v1_customer_segment_import_service_pb2_grpc,
)
from acme.forms.v1 import form_service_pb2 as forms_v1_form_service_pb2
from acme.forms.v1 import form_service_pb2_grpc as forms_v1_form_service_pb2_grpc
from acme.forms.v1 import forms_pb2 as forms_v1_forms_pb2
from acme.lineage.v1 import lineage_node_validation_service_pb2 as lineage_v1_lineage_node_validation_service_pb2
from acme.lineage.v1 import (
    lineage_node_validation_service_pb2_grpc as lineage_v1_lineage_node_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_service_pb2 as pipelines_v1_pipeline_service_pb2
from acme.pipelines.v1 import pipeline_service_pb2_grpc as pipelines_v1_pipeline_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayCustomerSegmentImportDescriptionRecord:
    """What replay_customer_segment_import_description keeps of each ValidateCustomerSegmentImport response."""

    description: str
    status: str
    name: str
    customer_segment_id: str


class ReplayCustomerSegmentImportDescriptionDestination(Protocol):
    """Where replay_customer_segment_import_description hands each record."""

    async def forward(self, record: ReplayCustomerSegmentImportDescriptionRecord) -> None: ...


class ReplayCustomerSegmentImportDescriptionForm:
    """Writes records to acme.forms.v1.FormService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forms_v1_form_service_pb2_grpc.FormServiceStub(channel)

    @retry_transient
    async def forward(self, record: ReplayCustomerSegmentImportDescriptionRecord) -> None:
        await self.stub.UpdateForm(
            forms_v1_form_service_pb2.UpdateFormRequest(
                form=forms_v1_forms_pb2.Form(number=record.description),
            ),
            timeout=30,
        )


class ReplayCustomerSegmentImportDescriptionPipeline:
    """Sends records to acme.pipelines.v1.PipelineService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_service_pb2_grpc.PipelineServiceStub(channel)

    async def forward(self, record: ReplayCustomerSegmentImportDescriptionRecord) -> None:
        await self.stub.SearchPipelines(
            pipelines_v1_pipeline_service_pb2.SearchPipelinesRequest(
                filter=pipelines_v1_pipeline_service_pb2.SearchPipelinesRequest.Filter(region=record.description),
            ),
            timeout=30,
        )


class ReplayCustomerSegmentImportDescriptionLineageNodeValidation:
    """Hands records to acme.lineage.v1.LineageNodeValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_validation_service_pb2_grpc.LineageNodeValidationServiceStub(channel)

    async def forward(self, record: ReplayCustomerSegmentImportDescriptionRecord) -> None:
        await self.stub.PreviewLineageNode(
            lineage_v1_lineage_node_validation_service_pb2.PreviewLineageNodeRequest(
                reason=record.status,
            ),
            timeout=30,
        )


async def replay_customer_segment_import_description(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerSegmentImportService/ValidateCustomerSegmentImport and hands what it keeps to
    the sink of its kind.
    """
    upstream = customers_v1_customer_segment_import_service_pb2_grpc.CustomerSegmentImportServiceStub(channel)
    reply = await upstream.ValidateCustomerSegmentImport(
        customers_v1_customer_segment_import_service_pb2.ValidateCustomerSegmentImportRequest(customer_segment_id="live-replay-customer-segment-import-description"),
        timeout=30,
    )
    item = ReplayCustomerSegmentImportDescriptionRecord(
        description=normalize(reply.customer_segment.description),
        status=reply.result.status,
        name=normalize(reply.customer_segment.name),
        customer_segment_id=normalize(reply.customer_segment.customer_segment_id),
    )
    sinks: list[ReplayCustomerSegmentImportDescriptionDestination] = [
        ReplayCustomerSegmentImportDescriptionForm(channel),
        ReplayCustomerSegmentImportDescriptionPipeline(channel),
        ReplayCustomerSegmentImportDescriptionLineageNodeValidation(channel),
    ]
    await sinks[1].forward(item)
