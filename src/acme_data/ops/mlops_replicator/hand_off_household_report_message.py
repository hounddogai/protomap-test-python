"""Hand off household report message: reads acme.customers.v1.HouseholdReportingService/FetchHouseholdReport and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import household_reporting_service_pb2 as customers_v1_household_reporting_service_pb2
from acme.customers.v1 import household_reporting_service_pb2_grpc as customers_v1_household_reporting_service_pb2_grpc
from acme.datasets.v1 import data_schema_calculation_service_pb2 as datasets_v1_data_schema_calculation_service_pb2
from acme.datasets.v1 import (
    data_schema_calculation_service_pb2_grpc as datasets_v1_data_schema_calculation_service_pb2_grpc,
)
from acme.labeling.v1 import annotation_validation_service_pb2 as labeling_v1_annotation_validation_service_pb2
from acme.labeling.v1 import (
    annotation_validation_service_pb2_grpc as labeling_v1_annotation_validation_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class HandOffHouseholdReportMessageRecord:
    """What hand_off_household_report_message keeps of each FetchHouseholdReport response."""

    message: str
    household_id: str
    correlation_id: str
    name: str


class HandOffHouseholdReportMessageSink(Protocol):
    """Where hand_off_household_report_message hands each record."""

    async def write(self, record: HandOffHouseholdReportMessageRecord) -> None: ...


class HandOffHouseholdReportMessageAnnotationValidation:
    """Sends records to acme.labeling.v1.AnnotationValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_annotation_validation_service_pb2_grpc.AnnotationValidationServiceStub(channel)

    async def write(self, record: HandOffHouseholdReportMessageRecord) -> None:
        await self.stub.ScoreAnnotation(
            labeling_v1_annotation_validation_service_pb2.ScoreAnnotationRequest(
                annotation=labeling_v1_labeling_pb2.Annotation(correlation_id=record.message),
                annotation_id=record.household_id,
                reason=record.correlation_id,
            ),
            timeout=30,
        )


class HandOffHouseholdReportMessageDataSchemaCalculation:
    """Writes records to acme.datasets.v1.DataSchemaCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_calculation_service_pb2_grpc.DataSchemaCalculationServiceStub(channel)

    async def write(self, record: HandOffHouseholdReportMessageRecord) -> None:
        await self.stub.ExplainDataSchemaCalculation(
            datasets_v1_data_schema_calculation_service_pb2.ExplainDataSchemaCalculationRequest(
                details=datasets_v1_data_schema_calculation_service_pb2.ExplainDataSchemaCalculationRequest.Details(
                    locale=record.message,
                ),
                reason=record.correlation_id,
            ),
            timeout=30,
        )


async def hand_off_household_report_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.HouseholdReportingService/FetchHouseholdReport and hands what it keeps to the sink of
    its kind.
    """
    upstream = customers_v1_household_reporting_service_pb2_grpc.HouseholdReportingServiceStub(channel)
    found = await upstream.FetchHouseholdReport(
        customers_v1_household_reporting_service_pb2.FetchHouseholdReportRequest(household_id="live-hand-off-household-report-message"),
        timeout=30,
    )
    record = HandOffHouseholdReportMessageRecord(
        message=normalize(found.result.message),
        household_id=normalize(found.household.household_id),
        correlation_id=found.result.correlation_id,
        name=found.household.name,
    )
    await act_on_hand_off_household_report_message(channel, "annotation-validation", record)


async def act_on_hand_off_household_report_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffHouseholdReportMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "annotation-validation": lambda: HandOffHouseholdReportMessageAnnotationValidation(channel).write(record),
        "data-schema-calculation": lambda: HandOffHouseholdReportMessageDataSchemaCalculation(channel).write(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
