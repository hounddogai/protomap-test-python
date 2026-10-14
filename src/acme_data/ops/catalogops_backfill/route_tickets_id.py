"""Route tickets id: reads acme.ticketing.v1.TicketService/ListTickets and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import household_validation_service_pb2 as customers_v1_household_validation_service_pb2
from acme.customers.v1 import (
    household_validation_service_pb2_grpc as customers_v1_household_validation_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_approval_service_pb2 as labeling_v1_label_set_approval_service_pb2
from acme.labeling.v1 import label_set_approval_service_pb2_grpc as labeling_v1_label_set_approval_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.ticketing.v1 import ticket_service_pb2 as ticketing_v1_ticket_service_pb2
from acme.ticketing.v1 import ticket_service_pb2_grpc as ticketing_v1_ticket_service_pb2_grpc

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteTicketsIdRecord:
    """What route_tickets_id keeps of each ListTickets response."""

    correlation_id: str
    message: str
    next_page_token: str


class RouteTicketsIdSink(Protocol):
    """Where route_tickets_id hands each record."""

    async def deliver(self, record: RouteTicketsIdRecord) -> None: ...


class RouteTicketsIdLabelSetApproval:
    """Hands records to acme.labeling.v1.LabelSetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_approval_service_pb2_grpc.LabelSetApprovalServiceStub(channel)

    async def deliver(self, record: RouteTicketsIdRecord) -> None:
        await self.stub.SubmitLabelSet(
            labeling_v1_label_set_approval_service_pb2.SubmitLabelSetRequest(
                details=labeling_v1_label_set_approval_service_pb2.SubmitLabelSetRequest.Details(
                    comment=record.message,
                ),
                label_set=labeling_v1_labeling_pb2.LabelSet(label_set_id=record.correlation_id),
                reason=record.next_page_token,
            ),
            timeout=30,
        )


class RouteTicketsIdHouseholdValidation:
    """Hands records to acme.customers.v1.HouseholdValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_validation_service_pb2_grpc.HouseholdValidationServiceStub(channel)

    async def deliver(self, record: RouteTicketsIdRecord) -> None:
        await self.stub.CheckHouseholdEligibility(
            customers_v1_household_validation_service_pb2.CheckHouseholdEligibilityRequest(
                household_id=record.message,
            ),
            timeout=30,
        )


class RouteTicketsIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def deliver(self, record: RouteTicketsIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def route_tickets_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.ticketing.v1.TicketService/ListTickets and hands what it keeps to the sink of its kind."""
    source = ticketing_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)
    got = await source.ListTickets(
        ticketing_v1_ticket_service_pb2.ListTicketsRequest(order_by="main-route-tickets-id"),
        timeout=30,
    )
    item = RouteTicketsIdRecord(
        correlation_id=normalize(got.result.correlation_id),
        message=normalize(got.result.message),
        next_page_token=got.page_info.next_page_token,
    )
    await dispatch_route_tickets_id(channel, "household-validation", item)


async def dispatch_route_tickets_id(channel: grpc.aio.Channel, kind: str, record: RouteTicketsIdRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = RouteTicketsIdLogOnly().deliver
    if kind == "label-set-approval":
        write = RouteTicketsIdLabelSetApproval(channel).deliver
    elif kind == "household-validation":
        write = RouteTicketsIdHouseholdValidation(channel).deliver
    await write(record)
