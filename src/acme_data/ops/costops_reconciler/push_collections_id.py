"""Push collections id: reads acme.merchandising.v1.CollectionQueryService/CountCollections and hands what it keeps
to the sink of its kind.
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
from acme.forecasting.v1 import (
    demand_forecast_approval_service_pb2 as forecasting_v1_demand_forecast_approval_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_approval_service_pb2_grpc as forecasting_v1_demand_forecast_approval_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_approval_service_pb2 as labeling_v1_annotation_approval_service_pb2
from acme.labeling.v1 import annotation_approval_service_pb2_grpc as labeling_v1_annotation_approval_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.merchandising.v1 import collection_query_service_pb2 as merchandising_v1_collection_query_service_pb2
from acme.merchandising.v1 import (
    collection_query_service_pb2_grpc as merchandising_v1_collection_query_service_pb2_grpc,
)


@dataclass(frozen=True)
class PushCollectionsIdRecord:
    """What push_collections_id keeps of each CountCollections response."""

    correlation_id: str
    message: str


class PushCollectionsIdDestination(Protocol):
    """Where push_collections_id hands each record."""

    async def forward(self, record: PushCollectionsIdRecord) -> None: ...


class PushCollectionsIdDemandForecastApproval:
    """Passes records to acme.forecasting.v1.DemandForecastApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_approval_service_pb2_grpc.DemandForecastApprovalServiceStub(channel)

    async def forward(self, record: PushCollectionsIdRecord) -> None:
        await self.stub.ListPendingDemandForecasts(
            forecasting_v1_demand_forecast_approval_service_pb2.ListPendingDemandForecastsRequest(
                order_by=record.message,
                filter=forecasting_v1_demand_forecast_approval_service_pb2.ListPendingDemandForecastsRequest.Filter(
                    region=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class PushCollectionsIdAnnotationApproval:
    """Sends records to acme.labeling.v1.AnnotationApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_approval_service_pb2_grpc.AnnotationApprovalServiceStub(channel)

    async def forward(self, record: PushCollectionsIdRecord) -> None:
        await self.stub.RecallAnnotation(
            labeling_v1_annotation_approval_service_pb2.RecallAnnotationRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(correlation_id=record.correlation_id),
                details=labeling_v1_annotation_approval_service_pb2.RecallAnnotationRequest.Details(
                    approver_email=record.message,
                ),
            ),
            timeout=10,
        )


class PushCollectionsIdCertificateCalculation:
    """Hands records to acme.certificates.v1.CertificateCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = certificates_v1_certificate_calculation_service_pb2_grpc.CertificateCalculationServiceStub(channel)

    async def forward(self, record: PushCollectionsIdRecord) -> None:
        await self.stub.RecalculateCertificates(
            certificates_v1_certificate_calculation_service_pb2.RecalculateCertificatesRequest(
                certificate_id=record.correlation_id,
                certificate=certificates_v1_certificates_pb2.Certificate(notes=record.message),
            ),
            timeout=10,
        )


async def push_collections_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.merchandising.v1.CollectionQueryService/CountCollections and hands what it keeps to the sink of
    its kind.
    """
    origin = merchandising_v1_collection_query_service_pb2_grpc.CollectionQueryServiceStub(channel)
    got = await origin.CountCollections(
        merchandising_v1_collection_query_service_pb2.CountCollectionsRequest(order_by="default-push-collections-id"),
        timeout=10,
    )
    item = PushCollectionsIdRecord(
        correlation_id=got.result.correlation_id,
        message=got.result.message,
    )
    await act_on_push_collections_id(channel, "certificate-calculation", item)


async def act_on_push_collections_id(channel: grpc.aio.Channel, kind: str, record: PushCollectionsIdRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "demand-forecast-approval": lambda: PushCollectionsIdDemandForecastApproval(channel).forward(record),
        "annotation-approval": lambda: PushCollectionsIdAnnotationApproval(channel).forward(record),
        "certificate-calculation": lambda: PushCollectionsIdCertificateCalculation(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
