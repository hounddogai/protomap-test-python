"""Route feature value source: reads acme.featurestore.v1.FeatureValueSyncService/PushFeatureValue and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.drivers.v1 import driver_query_service_pb2 as drivers_v1_driver_query_service_pb2
from acme.drivers.v1 import driver_query_service_pb2_grpc as drivers_v1_driver_query_service_pb2_grpc
from acme.featurestore.v1 import feature_value_sync_service_pb2 as featurestore_v1_feature_value_sync_service_pb2
from acme.featurestore.v1 import (
    feature_value_sync_service_pb2_grpc as featurestore_v1_feature_value_sync_service_pb2_grpc,
)
from acme.lineage.v1 import lineage_edge_approval_service_pb2 as lineage_v1_lineage_edge_approval_service_pb2
from acme.lineage.v1 import lineage_edge_approval_service_pb2_grpc as lineage_v1_lineage_edge_approval_service_pb2_grpc
from acme.prescriptions.v1 import prescription_service_pb2 as prescriptions_v1_prescription_service_pb2
from acme.prescriptions.v1 import prescription_service_pb2_grpc as prescriptions_v1_prescription_service_pb2_grpc
from acme.prescriptions.v1 import prescriptions_pb2 as prescriptions_v1_prescriptions_pb2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteFeatureValueSourceRecord:
    """What route_feature_value_source keeps of each PushFeatureValue response."""

    source: str
    reference_id: str
    message: str
    status: str


class RouteFeatureValueSourceTarget(Protocol):
    """Where route_feature_value_source hands each record."""

    async def apply(self, record: RouteFeatureValueSourceRecord) -> None: ...


class RouteFeatureValueSourcePrescription:
    """Passes records to acme.prescriptions.v1.PrescriptionService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_service_pb2_grpc.PrescriptionServiceStub(channel)

    async def apply(self, record: RouteFeatureValueSourceRecord) -> None:
        await self.stub.CreatePrescription(
            prescriptions_v1_prescription_service_pb2.CreatePrescriptionRequest(
                prescription=prescriptions_v1_prescriptions_pb2.Prescription(number=record.reference_id),
            ),
            timeout=15,
        )


class RouteFeatureValueSourceLineageEdgeApproval:
    """Sends records to acme.lineage.v1.LineageEdgeApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lineage_v1_lineage_edge_approval_service_pb2_grpc.LineageEdgeApprovalServiceStub(channel)

    async def apply(self, record: RouteFeatureValueSourceRecord) -> None:
        await self.stub.RecallLineageEdge(
            lineage_v1_lineage_edge_approval_service_pb2.RecallLineageEdgeRequest(
                details=lineage_v1_lineage_edge_approval_service_pb2.RecallLineageEdgeRequest.Details(
                    approver_email=record.reference_id,
                    comment=record.source,
                ),
            ),
            timeout=15,
        )


class RouteFeatureValueSourceDriverQuery:
    """Sends records to acme.drivers.v1.DriverQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = drivers_v1_driver_query_service_pb2_grpc.DriverQueryServiceStub(channel)

    async def apply(self, record: RouteFeatureValueSourceRecord) -> None:
        await self.stub.CountDrivers(
            drivers_v1_driver_query_service_pb2.CountDriversRequest(
                order_by=record.status,
            ),
            timeout=15,
        )


class RouteFeatureValueSourceLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: RouteFeatureValueSourceRecord) -> None:
        log.info("no sink for record %s", record.source)


async def route_feature_value_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueSyncService/PushFeatureValue and hands what it keeps to the sink of
    its kind.
    """
    source = featurestore_v1_feature_value_sync_service_pb2_grpc.FeatureValueSyncServiceStub(channel)
    got = await source.PushFeatureValue(
        featurestore_v1_feature_value_sync_service_pb2.PushFeatureValueRequest(feature_value_id="primary-route-feature-value-source"),
        timeout=15,
    )
    entry = RouteFeatureValueSourceRecord(
        source=got.feature_value.source,
        reference_id=got.outcome.reference_id,
        message=got.outcome.message,
        status=got.outcome.status,
    )
    await deliver_route_feature_value_source(channel, "prescription", entry)


async def deliver_route_feature_value_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteFeatureValueSourceRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: RouteFeatureValueSourceTarget = RouteFeatureValueSourceLogOnly()
    if kind == "prescription":
        sink = RouteFeatureValueSourcePrescription(channel)
    elif kind == "lineage-edge-approval":
        sink = RouteFeatureValueSourceLineageEdgeApproval(channel)
    elif kind == "driver-query":
        sink = RouteFeatureValueSourceDriverQuery(channel)
    await sink.apply(record)
