"""Relay feature value kind: reads acme.featurestore.v1.FeatureValueQueryService/PeekFeatureValue and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.audit.v1 import audit_event_service_pb2 as audit_v1_audit_event_service_pb2
from acme.audit.v1 import audit_event_service_pb2_grpc as audit_v1_audit_event_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.featurestore.v1 import feature_value_query_service_pb2 as featurestore_v1_feature_value_query_service_pb2
from acme.featurestore.v1 import (
    feature_value_query_service_pb2_grpc as featurestore_v1_feature_value_query_service_pb2_grpc,
)
from acme.lineage.v1 import impact_validation_service_pb2 as lineage_v1_impact_validation_service_pb2
from acme.lineage.v1 import impact_validation_service_pb2_grpc as lineage_v1_impact_validation_service_pb2_grpc
from acme.lineage.v1 import lineage_pb2 as lineage_v1_lineage_pb2
from acme.ratelimiting.v1 import rate_limit_service_pb2 as ratelimiting_v1_rate_limit_service_pb2
from acme.ratelimiting.v1 import rate_limit_service_pb2_grpc as ratelimiting_v1_rate_limit_service_pb2_grpc
from acme.ratelimiting.v1 import ratelimiting_pb2 as ratelimiting_v1_ratelimiting_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RelayFeatureValueKindRecord:
    """What relay_feature_value_kind keeps of each PeekFeatureValue response."""

    kind: str
    status: str
    correlation_id: str
    source: str


class RelayFeatureValueKindDestination(Protocol):
    """Where relay_feature_value_kind hands each record."""

    async def apply(self, record: RelayFeatureValueKindRecord) -> None: ...


class RelayFeatureValueKindImpactValidation:
    """Writes records to acme.lineage.v1.ImpactValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_impact_validation_service_pb2_grpc.ImpactValidationServiceStub(channel)

    async def apply(self, record: RelayFeatureValueKindRecord) -> None:
        await self.stub.LintImpacts(
            lineage_v1_impact_validation_service_pb2.LintImpactsRequest(
                impact=lineage_v1_lineage_pb2.Impact(subject=record.status, impact_id=record.kind),
                impact_id=record.correlation_id,
            ),
            timeout=30,
        )


class RelayFeatureValueKindAuditEvent:
    """Hands records to acme.audit.v1.AuditEventService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = audit_v1_audit_event_service_pb2_grpc.AuditEventServiceStub(channel)

    async def apply(self, record: RelayFeatureValueKindRecord) -> None:
        await self.stub.SearchAuditEvents(
            audit_v1_audit_event_service_pb2.SearchAuditEventsRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.status),
            ),
            timeout=30,
        )


class RelayFeatureValueKindRateLimit:
    """Passes records to acme.ratelimiting.v1.RateLimitService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ratelimiting_v1_rate_limit_service_pb2_grpc.RateLimitServiceStub(channel)

    async def apply(self, record: RelayFeatureValueKindRecord) -> None:
        await self.stub.UpdateRateLimit(
            ratelimiting_v1_rate_limit_service_pb2.UpdateRateLimitRequest(
                rate_limit=ratelimiting_v1_ratelimiting_pb2.RateLimit(
                    description=record.kind,
                    rate_limit_id=record.correlation_id,
                ),
            ),
            timeout=30,
        )


async def relay_feature_value_kind(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueQueryService/PeekFeatureValue and hands what it keeps to the sink of
    its kind.
    """
    origin = featurestore_v1_feature_value_query_service_pb2_grpc.FeatureValueQueryServiceStub(channel)
    reply = await origin.PeekFeatureValue(
        featurestore_v1_feature_value_query_service_pb2.PeekFeatureValueRequest(feature_value_id="main-relay-feature-value-kind"),
        timeout=30,
    )
    row = RelayFeatureValueKindRecord(
        kind=reply.feature_value.kind,
        status=normalize(reply.result.status),
        correlation_id=reply.result.correlation_id,
        source=reply.feature_value.source,
    )
    sinks: dict[str, RelayFeatureValueKindDestination] = {
        "impact-validation": RelayFeatureValueKindImpactValidation(channel),
        "audit-event": RelayFeatureValueKindAuditEvent(channel),
        "rate-limit": RelayFeatureValueKindRateLimit(channel),
    }
    await route_relay_feature_value_kind(row, "rate-limit", sinks)


async def route_relay_feature_value_kind(
    record: RelayFeatureValueKindRecord,
    kind: str,
    sinks: dict[str,
    RelayFeatureValueKindDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    if kind not in sinks:
        raise LookupError(f"no sink registered for {kind!r}")
    await sinks[kind].apply(record)
