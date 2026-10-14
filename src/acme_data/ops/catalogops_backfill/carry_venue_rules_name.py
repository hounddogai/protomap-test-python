"""Carry venue rules name: reads acme.venues.v1.VenueValidationService/GetVenueRules and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datasets.v1 import dataset_approval_service_pb2 as datasets_v1_dataset_approval_service_pb2
from acme.datasets.v1 import dataset_approval_service_pb2_grpc as datasets_v1_dataset_approval_service_pb2_grpc
from acme.featurestore.v1 import entity_approval_service_pb2 as featurestore_v1_entity_approval_service_pb2
from acme.featurestore.v1 import entity_approval_service_pb2_grpc as featurestore_v1_entity_approval_service_pb2_grpc
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.metrics.v1 import metric_alert_validation_service_pb2 as metrics_v1_metric_alert_validation_service_pb2
from acme.metrics.v1 import (
    metric_alert_validation_service_pb2_grpc as metrics_v1_metric_alert_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metrics_pb2 as metrics_v1_metrics_pb2
from acme.venues.v1 import venue_validation_service_pb2 as venues_v1_venue_validation_service_pb2
from acme.venues.v1 import venue_validation_service_pb2_grpc as venues_v1_venue_validation_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class CarryVenueRulesNameRecord:
    """What carry_venue_rules_name keeps of each GetVenueRules response."""

    name: str
    code: str
    status: str
    correlation_id: str


class CarryVenueRulesNameDestination(Protocol):
    """Where carry_venue_rules_name hands each record."""

    async def deliver(self, record: CarryVenueRulesNameRecord) -> None: ...


class CarryVenueRulesNameEntityApproval:
    """Hands records to acme.featurestore.v1.EntityApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_entity_approval_service_pb2_grpc.EntityApprovalServiceStub(channel)

    async def deliver(self, record: CarryVenueRulesNameRecord) -> None:
        await self.stub.CommentEntityApproval(
            featurestore_v1_entity_approval_service_pb2.CommentEntityApprovalRequest(
                entity=featurestore_v1_featurestore_pb2.Entity(entity_id=record.status),
            ),
            timeout=15,
        )


class CarryVenueRulesNameMetricAlertValidation:
    """Hands records to acme.metrics.v1.MetricAlertValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_validation_service_pb2_grpc.MetricAlertValidationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: CarryVenueRulesNameRecord) -> None:
        await self.stub.ScoreMetricAlert(
            metrics_v1_metric_alert_validation_service_pb2.ScoreMetricAlertRequest(
                metric_alert=metrics_v1_metrics_pb2.MetricAlert(name=record.correlation_id),
                metric_alert_id=record.code,
            ),
            timeout=15,
        )


class CarryVenueRulesNameDatasetApproval:
    """Passes records to acme.datasets.v1.DatasetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_approval_service_pb2_grpc.DatasetApprovalServiceStub(channel)

    async def deliver(self, record: CarryVenueRulesNameRecord) -> None:
        await self.stub.SubmitDataset(
            datasets_v1_dataset_approval_service_pb2.SubmitDatasetRequest(
                details=datasets_v1_dataset_approval_service_pb2.SubmitDatasetRequest.Details(
                    approver_email=record.code,
                ),
            ),
            timeout=15,
        )


async def carry_venue_rules_name(channel: grpc.aio.Channel) -> None:
    """Reads acme.venues.v1.VenueValidationService/GetVenueRules and hands what it keeps to the sink of its kind."""
    source = venues_v1_venue_validation_service_pb2_grpc.VenueValidationServiceStub(channel)
    response = await source.GetVenueRules(
        venues_v1_venue_validation_service_pb2.GetVenueRulesRequest(venue_id="nightly-carry-venue-rules-name"),
        timeout=15,
    )
    row = CarryVenueRulesNameRecord(
        name=response.venue.name,
        code=response.venue.code,
        status=response.result.status,
        correlation_id=response.result.correlation_id,
    )
    sinks: dict[str, CarryVenueRulesNameDestination] = {
        "entity-approval": CarryVenueRulesNameEntityApproval(channel),
        "metric-alert-validation": CarryVenueRulesNameMetricAlertValidation(channel),
        "dataset-approval": CarryVenueRulesNameDatasetApproval(channel),
    }
    await route_carry_venue_rules_name(row, "metric-alert-validation", sinks)


async def route_carry_venue_rules_name(
    record: CarryVenueRulesNameRecord,
    kind: str,
    sinks: dict[str,
    CarryVenueRulesNameDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.deliver(record)
