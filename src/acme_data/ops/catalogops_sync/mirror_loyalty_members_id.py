"""Mirror loyalty members id: reads acme.loyalty.v1.LoyaltyMemberQueryService/SuggestLoyaltyMembers and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.certificates.v1 import (
    certificate_calculation_service_pb2 as certificates_v1_certificate_calculation_service_pb2,
)
from acme.certificates.v1 import (
    certificate_calculation_service_pb2_grpc as certificates_v1_certificate_calculation_service_pb2_grpc,
)
from acme.certificates.v1 import certificates_pb2 as certificates_v1_certificates_pb2
from acme.loyalty.v1 import loyalty_member_query_service_pb2 as loyalty_v1_loyalty_member_query_service_pb2
from acme.loyalty.v1 import loyalty_member_query_service_pb2_grpc as loyalty_v1_loyalty_member_query_service_pb2_grpc
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2 as ratelimiting_v1_rate_limit_calculation_service_pb2,
)
from acme.ratelimiting.v1 import (
    rate_limit_calculation_service_pb2_grpc as ratelimiting_v1_rate_limit_calculation_service_pb2_grpc,
)
from acme.ratelimiting.v1 import ratelimiting_pb2 as ratelimiting_v1_ratelimiting_pb2
from acme.recommendations.v1 import (
    interaction_approval_service_pb2 as recommendations_v1_interaction_approval_service_pb2,
)
from acme.recommendations.v1 import (
    interaction_approval_service_pb2_grpc as recommendations_v1_interaction_approval_service_pb2_grpc,
)
from acme.recommendations.v1 import recommendations_pb2 as recommendations_v1_recommendations_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorLoyaltyMembersIdRecord:
    """What mirror_loyalty_members_id keeps of each SuggestLoyaltyMembers response."""

    correlation_id: str
    message: str
    status: str


class MirrorLoyaltyMembersIdWriter(Protocol):
    """Where mirror_loyalty_members_id hands each record."""

    async def send(self, record: MirrorLoyaltyMembersIdRecord) -> None: ...


class MirrorLoyaltyMembersIdRateLimitCalculation:
    """Hands records to acme.ratelimiting.v1.RateLimitCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_calculation_service_pb2_grpc.RateLimitCalculationServiceStub(channel)

    @retry_transient
    async def send(self, record: MirrorLoyaltyMembersIdRecord) -> None:
        await self.stub.QuoteRateLimit(
            ratelimiting_v1_rate_limit_calculation_service_pb2.QuoteRateLimitRequest(
                rate_limit=ratelimiting_v1_ratelimiting_pb2.RateLimit(rate_limit_id=record.status),
            ),
            timeout=15,
        )


class MirrorLoyaltyMembersIdCertificateCalculation:
    """Hands records to acme.certificates.v1.CertificateCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = certificates_v1_certificate_calculation_service_pb2_grpc.CertificateCalculationServiceStub(channel)

    async def send(self, record: MirrorLoyaltyMembersIdRecord) -> None:
        await self.stub.CompareCertificateOptions(
            certificates_v1_certificate_calculation_service_pb2.CompareCertificateOptionsRequest(
                certificate=certificates_v1_certificates_pb2.Certificate(certificate_id=record.message),
                reason=record.status,
                certificate_id=record.correlation_id,
            ),
            timeout=15,
        )


class MirrorLoyaltyMembersIdInteractionApproval:
    """Hands records to acme.recommendations.v1.InteractionApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recommendations_v1_interaction_approval_service_pb2_grpc.InteractionApprovalServiceStub(channel)

    async def send(self, record: MirrorLoyaltyMembersIdRecord) -> None:
        await self.stub.CommentInteractionApproval(
            recommendations_v1_interaction_approval_service_pb2.CommentInteractionApprovalRequest(
                details=recommendations_v1_interaction_approval_service_pb2.CommentInteractionApprovalRequest.Details(
                    approver_email=record.correlation_id,
                ),
                interaction=recommendations_v1_recommendations_pb2.Interaction(
                    source=record.status,
                    kind=record.message,
                ),
            ),
            timeout=15,
        )


async def mirror_loyalty_members_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.loyalty.v1.LoyaltyMemberQueryService/SuggestLoyaltyMembers and hands what it keeps to the sink of
    its kind.
    """
    origin = loyalty_v1_loyalty_member_query_service_pb2_grpc.LoyaltyMemberQueryServiceStub(channel)
    got = await origin.SuggestLoyaltyMembers(
        loyalty_v1_loyalty_member_query_service_pb2.SuggestLoyaltyMembersRequest(order_by="live-mirror-loyalty-members-id"),
        timeout=15,
    )
    row = MirrorLoyaltyMembersIdRecord(
        correlation_id=got.result.correlation_id,
        message=got.result.message,
        status=normalize(got.result.status),
    )
    sinks: dict[str, MirrorLoyaltyMembersIdWriter] = {
        "rate-limit-calculation": MirrorLoyaltyMembersIdRateLimitCalculation(channel),
        "certificate-calculation": MirrorLoyaltyMembersIdCertificateCalculation(channel),
        "interaction-approval": MirrorLoyaltyMembersIdInteractionApproval(channel),
    }
    for kind, sink in sinks.items():
        if kind != "interaction-approval":
            continue
        await sink.send(row)
