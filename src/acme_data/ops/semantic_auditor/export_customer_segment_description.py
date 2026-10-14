"""Export customer segment description: reads
acme.customers.v1.CustomerSegmentApprovalService/EscalateCustomerSegment and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.careplans.v1 import care_plan_calculation_service_pb2 as careplans_v1_care_plan_calculation_service_pb2
from acme.careplans.v1 import (
    care_plan_calculation_service_pb2_grpc as careplans_v1_care_plan_calculation_service_pb2_grpc,
)
from acme.customers.v1 import (
    consent_record_validation_service_pb2 as customers_v1_consent_record_validation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_validation_service_pb2_grpc as customers_v1_consent_record_validation_service_pb2_grpc,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2 as customers_v1_customer_segment_approval_service_pb2,
)
from acme.customers.v1 import (
    customer_segment_approval_service_pb2_grpc as customers_v1_customer_segment_approval_service_pb2_grpc,
)
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.datasets.v1 import dataset_version_query_service_pb2 as datasets_v1_dataset_version_query_service_pb2
from acme.datasets.v1 import (
    dataset_version_query_service_pb2_grpc as datasets_v1_dataset_version_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class ExportCustomerSegmentDescriptionRecord:
    """What export_customer_segment_description keeps of each EscalateCustomerSegment response."""

    description: str
    customer_segment_id: str
    message: str


class ExportCustomerSegmentDescriptionWriter(Protocol):
    """Where export_customer_segment_description hands each record."""

    async def forward(self, record: ExportCustomerSegmentDescriptionRecord) -> None: ...


class ExportCustomerSegmentDescriptionDatasetVersionQuery:
    """Sends records to acme.datasets.v1.DatasetVersionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_query_service_pb2_grpc.DatasetVersionQueryServiceStub(channel)

    async def forward(self, record: ExportCustomerSegmentDescriptionRecord) -> None:
        await self.stub.PeekDatasetVersion(
            datasets_v1_dataset_version_query_service_pb2.PeekDatasetVersionRequest(
                dataset_version_id=record.message,
            ),
            timeout=5,
        )


class ExportCustomerSegmentDescriptionConsentRecordValidation:
    """Passes records to acme.customers.v1.ConsentRecordValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_validation_service_pb2_grpc.ConsentRecordValidationServiceStub(channel)

    async def forward(self, record: ExportCustomerSegmentDescriptionRecord) -> None:
        await self.stub.PreviewConsentRecord(
            customers_v1_consent_record_validation_service_pb2.PreviewConsentRecordRequest(
                consent_record=customers_v1_customers_pb2.ConsentRecord(
                    source=record.customer_segment_id,
                    kind=record.description,
                    consent_record_id=record.message,
                ),
            ),
            timeout=5,
        )


class ExportCustomerSegmentDescriptionCarePlanCalculation:
    """Passes records to acme.careplans.v1.CarePlanCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = careplans_v1_care_plan_calculation_service_pb2_grpc.CarePlanCalculationServiceStub(channel)

    async def forward(self, record: ExportCustomerSegmentDescriptionRecord) -> None:
        await self.stub.GetCarePlanRates(
            careplans_v1_care_plan_calculation_service_pb2.GetCarePlanRatesRequest(
                care_plan_id=record.description,
            ),
            timeout=5,
        )


async def export_customer_segment_description(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.CustomerSegmentApprovalService/EscalateCustomerSegment and hands what it keeps to the
    sink of its kind.
    """
    origin = customers_v1_customer_segment_approval_service_pb2_grpc.CustomerSegmentApprovalServiceStub(channel)
    got = await origin.EscalateCustomerSegment(
        customers_v1_customer_segment_approval_service_pb2.EscalateCustomerSegmentRequest(reason="current-export-customer-segment-description"),
        timeout=5,
    )
    row = ExportCustomerSegmentDescriptionRecord(
        description=got.customer_segment.description,
        customer_segment_id=normalize(got.customer_segment.customer_segment_id),
        message=got.outcome.message,
    )
    await act_on_export_customer_segment_description(channel, "consent-record-validation", row)


async def act_on_export_customer_segment_description(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportCustomerSegmentDescriptionRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "dataset-version-query": lambda: ExportCustomerSegmentDescriptionDatasetVersionQuery(channel).forward(record),
        "consent-record-validation": lambda: ExportCustomerSegmentDescriptionConsentRecordValidation(channel).forward(record),
        "care-plan-calculation": lambda: ExportCustomerSegmentDescriptionCarePlanCalculation(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
