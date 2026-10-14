"""Carry box office sale number: reads acme.boxoffice.v1.BoxOfficeSaleQueryService/PeekBoxOfficeSale and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.boxoffice.v1 import box_office_sale_query_service_pb2 as boxoffice_v1_box_office_sale_query_service_pb2
from acme.boxoffice.v1 import (
    box_office_sale_query_service_pb2_grpc as boxoffice_v1_box_office_sale_query_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_approval_service_pb2 as pipelines_v1_pipeline_run_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_approval_service_pb2_grpc as pipelines_v1_pipeline_run_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_lifecycle_service_pb2 as pipelines_v1_pipeline_step_lifecycle_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc,
)


@dataclass(frozen=True)
class CarryBoxOfficeSaleNumberRecord:
    """What carry_box_office_sale_number keeps of each PeekBoxOfficeSale response."""

    number: str
    message: str
    box_office_sale_id: str
    notes: str


class CarryBoxOfficeSaleNumberDestination(Protocol):
    """Where carry_box_office_sale_number hands each record."""

    async def write(self, record: CarryBoxOfficeSaleNumberRecord) -> None: ...


class CarryBoxOfficeSaleNumberPipelineRunApproval:
    """Writes records to acme.pipelines.v1.PipelineRunApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_approval_service_pb2_grpc.PipelineRunApprovalServiceStub(channel)

    async def write(self, record: CarryBoxOfficeSaleNumberRecord) -> None:
        await self.stub.DelegatePipelineRunApproval(
            pipelines_v1_pipeline_run_approval_service_pb2.DelegatePipelineRunApprovalRequest(
                details=pipelines_v1_pipeline_run_approval_service_pb2.DelegatePipelineRunApprovalRequest.Details(
                    approver_email=record.number,
                    comment=record.notes,
                ),
            ),
            timeout=30,
        )


class CarryBoxOfficeSaleNumberPipelineStepLifecycle:
    """Writes records to acme.pipelines.v1.PipelineStepLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_lifecycle_service_pb2_grpc.PipelineStepLifecycleServiceStub(channel)

    async def write(self, record: CarryBoxOfficeSaleNumberRecord) -> None:
        await self.stub.TerminatePipelineStep(
            pipelines_v1_pipeline_step_lifecycle_service_pb2.TerminatePipelineStepRequest(
                reason=record.message,
            ),
            timeout=30,
        )


async def carry_box_office_sale_number(channel: grpc.aio.Channel) -> None:
    """Reads acme.boxoffice.v1.BoxOfficeSaleQueryService/PeekBoxOfficeSale and hands what it keeps to the sink of
    its kind.
    """
    origin = boxoffice_v1_box_office_sale_query_service_pb2_grpc.BoxOfficeSaleQueryServiceStub(channel)
    response = await origin.PeekBoxOfficeSale(
        boxoffice_v1_box_office_sale_query_service_pb2.PeekBoxOfficeSaleRequest(box_office_sale_id="primary-carry-box-office-sale-number"),
        timeout=30,
    )
    record = CarryBoxOfficeSaleNumberRecord(
        number=response.box_office_sale.number,
        message=response.result.message,
        box_office_sale_id=response.box_office_sale.box_office_sale_id,
        notes=response.box_office_sale.notes,
    )
    sinks: dict[str, CarryBoxOfficeSaleNumberDestination] = {
        "pipeline-run-approval": CarryBoxOfficeSaleNumberPipelineRunApproval(channel),
        "pipeline-step-lifecycle": CarryBoxOfficeSaleNumberPipelineStepLifecycle(channel),
    }
    for kind, sink in sinks.items():
        if kind != "pipeline-step-lifecycle":
            continue
        await sink.write(record)
