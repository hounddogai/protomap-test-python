"""Propagate box office sale message: reads acme.boxoffice.v1.BoxOfficeSaleCalculationService/CalculateBoxOfficeSale
and hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.boxoffice.v1 import (
    box_office_sale_calculation_service_pb2 as boxoffice_v1_box_office_sale_calculation_service_pb2,
)
from acme.boxoffice.v1 import (
    box_office_sale_calculation_service_pb2_grpc as boxoffice_v1_box_office_sale_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_view_approval_service_pb2 as featurestore_v1_feature_view_approval_service_pb2
from acme.featurestore.v1 import (
    feature_view_approval_service_pb2_grpc as featurestore_v1_feature_view_approval_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.labeling.v1 import label_set_reporting_service_pb2 as labeling_v1_label_set_reporting_service_pb2
from acme.labeling.v1 import label_set_reporting_service_pb2_grpc as labeling_v1_label_set_reporting_service_pb2_grpc
from acme.pipelines.v1 import pipeline_validation_service_pb2 as pipelines_v1_pipeline_validation_service_pb2
from acme.pipelines.v1 import pipeline_validation_service_pb2_grpc as pipelines_v1_pipeline_validation_service_pb2_grpc


@dataclass(frozen=True)
class PropagateBoxOfficeSaleMessageRecord:
    """What propagate_box_office_sale_message keeps of each CalculateBoxOfficeSale response."""

    message: str
    currency_code: str


class PropagateBoxOfficeSaleMessageSink(Protocol):
    """Where propagate_box_office_sale_message hands each record."""

    async def deliver(self, record: PropagateBoxOfficeSaleMessageRecord) -> None: ...


class PropagateBoxOfficeSaleMessageFeatureViewApproval:
    """Hands records to acme.featurestore.v1.FeatureViewApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_approval_service_pb2_grpc.FeatureViewApprovalServiceStub(channel)

    async def deliver(self, record: PropagateBoxOfficeSaleMessageRecord) -> None:
        await self.stub.RejectFeatureView(
            featurestore_v1_feature_view_approval_service_pb2.RejectFeatureViewRequest(
                feature_view=featurestore_v1_featurestore_pb2.FeatureView(name=record.message),
            ),
            timeout=30,
        )


class PropagateBoxOfficeSaleMessagePipelineValidation:
    """Passes records to acme.pipelines.v1.PipelineValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_validation_service_pb2_grpc.PipelineValidationServiceStub(channel)

    async def deliver(self, record: PropagateBoxOfficeSaleMessageRecord) -> None:
        await self.stub.ValidatePipeline(
            pipelines_v1_pipeline_validation_service_pb2.ValidatePipelineRequest(
                details=pipelines_v1_pipeline_validation_service_pb2.ValidatePipelineRequest.Details(
                    locale=record.message,
                ),
            ),
            timeout=30,
        )


class PropagateBoxOfficeSaleMessageLabelSetReporting:
    """Passes records to acme.labeling.v1.LabelSetReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_reporting_service_pb2_grpc.LabelSetReportingServiceStub(channel)

    async def deliver(self, record: PropagateBoxOfficeSaleMessageRecord) -> None:
        await self.stub.CountLabelSetTotals(
            labeling_v1_label_set_reporting_service_pb2.CountLabelSetTotalsRequest(
                order_by=record.currency_code,
            ),
            timeout=30,
        )


async def propagate_box_office_sale_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.boxoffice.v1.BoxOfficeSaleCalculationService/CalculateBoxOfficeSale and hands what it keeps to the
    sink of its kind.
    """
    source = boxoffice_v1_box_office_sale_calculation_service_pb2_grpc.BoxOfficeSaleCalculationServiceStub(channel)
    response = await source.CalculateBoxOfficeSale(
        boxoffice_v1_box_office_sale_calculation_service_pb2.CalculateBoxOfficeSaleRequest(box_office_sale_id="live-propagate-box-office-sale-message"),
        timeout=30,
    )
    item = PropagateBoxOfficeSaleMessageRecord(
        message=response.result.message,
        currency_code=response.breakdown.currency_code,
    )
    await act_on_propagate_box_office_sale_message(channel, "feature-view-approval", item)


async def act_on_propagate_box_office_sale_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateBoxOfficeSaleMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "feature-view-approval": lambda: PropagateBoxOfficeSaleMessageFeatureViewApproval(channel).deliver(record),
        "pipeline-validation": lambda: PropagateBoxOfficeSaleMessagePipelineValidation(channel).deliver(record),
        "label-set-reporting": lambda: PropagateBoxOfficeSaleMessageLabelSetReporting(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
