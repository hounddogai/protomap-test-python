"""Settle appointment title: reads acme.appointments.v1.AppointmentQueryService/PeekAppointment and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.boxoffice.v1 import box_office_sale_service_pb2 as boxoffice_v1_box_office_sale_service_pb2
from acme.boxoffice.v1 import box_office_sale_service_pb2_grpc as boxoffice_v1_box_office_sale_service_pb2_grpc
from acme.careplans.v1 import care_plan_service_pb2 as careplans_v1_care_plan_service_pb2
from acme.careplans.v1 import care_plan_service_pb2_grpc as careplans_v1_care_plan_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.labeling.v1 import annotation_validation_service_pb2 as labeling_v1_annotation_validation_service_pb2
from acme.labeling.v1 import (
    annotation_validation_service_pb2_grpc as labeling_v1_annotation_validation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.lineage.v1 import lineage_node_approval_service_pb2 as lineage_v1_lineage_node_approval_service_pb2
from acme.lineage.v1 import lineage_node_approval_service_pb2_grpc as lineage_v1_lineage_node_approval_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettleAppointmentTitleRecord:
    """What settle_appointment_title keeps of each PeekAppointment response."""

    title: str
    appointment_id: str


class SettleAppointmentTitleTarget(Protocol):
    """Where settle_appointment_title hands each record."""

    async def forward(self, record: SettleAppointmentTitleRecord) -> None: ...


class SettleAppointmentTitleLineageNodeApproval:
    """Sends records to acme.lineage.v1.LineageNodeApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_node_approval_service_pb2_grpc.LineageNodeApprovalServiceStub(channel)

    async def forward(self, record: SettleAppointmentTitleRecord) -> None:
        await self.stub.DelegateLineageNodeApproval(
            lineage_v1_lineage_node_approval_service_pb2.DelegateLineageNodeApprovalRequest(
                lineage_node_id=record.title,
                details=lineage_v1_lineage_node_approval_service_pb2.DelegateLineageNodeApprovalRequest.Details(
                    approver_email=record.appointment_id,
                ),
            ),
            timeout=5,
        )


class SettleAppointmentTitleAnnotationValidation:
    """Writes records to acme.labeling.v1.AnnotationValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_validation_service_pb2_grpc.AnnotationValidationServiceStub(channel)

    async def forward(self, record: SettleAppointmentTitleRecord) -> None:
        await self.stub.ExplainAnnotationDecision(
            labeling_v1_annotation_validation_service_pb2.ExplainAnnotationDecisionRequest(
                reason=record.appointment_id,
                annotation=labeling_v1_labeling_pb2.Annotation(kind=record.title),
            ),
            timeout=5,
        )


class SettleAppointmentTitleCarePlan:
    """Sends records to acme.careplans.v1.CarePlanService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_service_pb2_grpc.CarePlanServiceStub(channel)

    @retry_transient
    async def forward(self, record: SettleAppointmentTitleRecord) -> None:
        await self.stub.DeleteCarePlan(
            careplans_v1_care_plan_service_pb2.DeleteCarePlanRequest(
                reason=record.appointment_id,
                etag=record.title,
            ),
            timeout=5,
        )


class SettleAppointmentTitleBoxOfficeSale:
    """Sends records to acme.boxoffice.v1.BoxOfficeSaleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = boxoffice_v1_box_office_sale_service_pb2_grpc.BoxOfficeSaleServiceStub(channel)

    async def forward(self, record: SettleAppointmentTitleRecord) -> None:
        await self.stub.SearchBoxOfficeSales(
            boxoffice_v1_box_office_sale_service_pb2.SearchBoxOfficeSalesRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.title),
            ),
            timeout=5,
        )


async def settle_appointment_title(channel: grpc.aio.Channel) -> None:
    """Reads acme.appointments.v1.AppointmentQueryService/PeekAppointment and hands what it keeps to the sink of its
    kind.
    """
    reader = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)
    response = await reader.PeekAppointment(
        appointments_v1_appointment_query_service_pb2.PeekAppointmentRequest(appointment_id="live-settle-appointment-title"),
        timeout=5,
    )
    item = SettleAppointmentTitleRecord(
        title=response.appointment.title,
        appointment_id=response.appointment.appointment_id,
    )
    sinks: dict[str, SettleAppointmentTitleTarget] = {
        "lineage-node-approval": SettleAppointmentTitleLineageNodeApproval(channel),
        "annotation-validation": SettleAppointmentTitleAnnotationValidation(channel),
        "care-plan": SettleAppointmentTitleCarePlan(channel),
        "box-office-sale": SettleAppointmentTitleBoxOfficeSale(channel),
    }
    for kind, sink in sinks.items():
        if kind != "lineage-node-approval":
            continue
        await sink.forward(item)
