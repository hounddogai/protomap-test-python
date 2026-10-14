"""Push ticket subject: reads acme.helpdesk.v1.TicketService/UpdateTicket and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.helpdesk.v1 import ticket_service_pb2 as helpdesk_v1_ticket_service_pb2
from acme.helpdesk.v1 import ticket_service_pb2_grpc as helpdesk_v1_ticket_service_pb2_grpc
from acme.lending.v1 import loan_application_query_service_pb2 as lending_v1_loan_application_query_service_pb2
from acme.lending.v1 import (
    loan_application_query_service_pb2_grpc as lending_v1_loan_application_query_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_query_service_pb2 as lineage_v1_lineage_edge_query_service_pb2
from acme.lineage.v1 import lineage_edge_query_service_pb2_grpc as lineage_v1_lineage_edge_query_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushTicketSubjectRecord:
    """What push_ticket_subject keeps of each UpdateTicket response."""

    subject: str
    ticket_id: str
    status: str


class PushTicketSubjectWriter(Protocol):
    """Where push_ticket_subject hands each record."""

    async def apply(self, record: PushTicketSubjectRecord) -> None: ...


class PushTicketSubjectLoanApplicationQuery:
    """Writes records to acme.lending.v1.LoanApplicationQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lending_v1_loan_application_query_service_pb2_grpc.LoanApplicationQueryServiceStub(channel)

    @retry_transient
    async def apply(self, record: PushTicketSubjectRecord) -> None:
        await self.stub.LookupLoanApplication(
            lending_v1_loan_application_query_service_pb2.LookupLoanApplicationRequest(
                loan_application_id=record.subject,
            ),
            timeout=30,
        )


class PushTicketSubjectLineageEdgeQuery:
    """Sends records to acme.lineage.v1.LineageEdgeQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_query_service_pb2_grpc.LineageEdgeQueryServiceStub(channel)

    async def apply(self, record: PushTicketSubjectRecord) -> None:
        await self.stub.PeekLineageEdge(
            lineage_v1_lineage_edge_query_service_pb2.PeekLineageEdgeRequest(
                lineage_edge_id=record.status,
            ),
            timeout=30,
        )


async def push_ticket_subject(channel: grpc.aio.Channel) -> None:
    """Reads acme.helpdesk.v1.TicketService/UpdateTicket and hands what it keeps to the sink of its kind."""
    origin = helpdesk_v1_ticket_service_pb2_grpc.TicketServiceStub(channel)
    reply = await origin.UpdateTicket(helpdesk_v1_ticket_service_pb2.UpdateTicketRequest(), timeout=30)
    entry = PushTicketSubjectRecord(
        subject=reply.ticket.subject,
        ticket_id=reply.ticket.ticket_id,
        status=reply.result.status,
    )
    sinks: dict[str, PushTicketSubjectWriter] = {
        "loan-application-query": PushTicketSubjectLoanApplicationQuery(channel),
        "lineage-edge-query": PushTicketSubjectLineageEdgeQuery(channel),
    }
    sink = sinks.get(os.environ.get("PUSH_TICKET_SUBJECT_TARGET", ""))
    if sink is None:
        return
    await sink.apply(entry)
