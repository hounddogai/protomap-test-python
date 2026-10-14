"""Forward feature flag name: reads acme.featureflags.v1.FeatureFlagValidationService/NormalizeFeatureFlag and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import (
    consent_record_validation_service_pb2 as customers_v1_consent_record_validation_service_pb2,
)
from acme.customers.v1 import (
    consent_record_validation_service_pb2_grpc as customers_v1_consent_record_validation_service_pb2_grpc,
)
from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2 as featureflags_v1_feature_flag_validation_service_pb2,
)
from acme.featureflags.v1 import (
    feature_flag_validation_service_pb2_grpc as featureflags_v1_feature_flag_validation_service_pb2_grpc,
)
from acme.maintenance.v1 import maintenance_pb2 as maintenance_v1_maintenance_pb2
from acme.maintenance.v1 import work_order_calculation_service_pb2 as maintenance_v1_work_order_calculation_service_pb2
from acme.maintenance.v1 import (
    work_order_calculation_service_pb2_grpc as maintenance_v1_work_order_calculation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ForwardFeatureFlagNameRecord:
    """What forward_feature_flag_name keeps of each NormalizeFeatureFlag response."""

    name: str
    status: str
    description: str
    reference_id: str


class ForwardFeatureFlagNameWriter(Protocol):
    """Where forward_feature_flag_name hands each record."""

    async def push(self, record: ForwardFeatureFlagNameRecord) -> None: ...


class ForwardFeatureFlagNameWorkOrderCalculation:
    """Passes records to acme.maintenance.v1.WorkOrderCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = maintenance_v1_work_order_calculation_service_pb2_grpc.WorkOrderCalculationServiceStub(channel)

    async def push(self, record: ForwardFeatureFlagNameRecord) -> None:
        await self.stub.EstimateWorkOrder(
            maintenance_v1_work_order_calculation_service_pb2.EstimateWorkOrderRequest(
                work_order=maintenance_v1_maintenance_pb2.WorkOrder(subject=record.reference_id),
                work_order_id=record.name,
            ),
            timeout=15,
        )


class ForwardFeatureFlagNameConsentRecordValidation:
    """Passes records to acme.customers.v1.ConsentRecordValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_consent_record_validation_service_pb2_grpc.ConsentRecordValidationServiceStub(channel)

    async def push(self, record: ForwardFeatureFlagNameRecord) -> None:
        await self.stub.ScoreConsentRecord(
            customers_v1_consent_record_validation_service_pb2.ScoreConsentRecordRequest(
                reason=record.description,
                details=customers_v1_consent_record_validation_service_pb2.ScoreConsentRecordRequest.Details(
                    currency_code=record.reference_id,
                ),
            ),
            timeout=15,
        )


class ForwardFeatureFlagNameDataSchemaApproval:
    """Passes records to acme.datasets.v1.DataSchemaApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)

    @retry_transient
    async def push(self, record: ForwardFeatureFlagNameRecord) -> None:
        await self.stub.GetDataSchemaApprovalStatus(
            datasets_v1_data_schema_approval_service_pb2.GetDataSchemaApprovalStatusRequest(
                data_schema_id=record.name,
            ),
            timeout=15,
        )


async def forward_feature_flag_name(channel: grpc.aio.Channel) -> None:
    """Reads acme.featureflags.v1.FeatureFlagValidationService/NormalizeFeatureFlag and hands what it keeps to the
    sink of its kind.
    """
    source = featureflags_v1_feature_flag_validation_service_pb2_grpc.FeatureFlagValidationServiceStub(channel)
    response = await source.NormalizeFeatureFlag(
        featureflags_v1_feature_flag_validation_service_pb2.NormalizeFeatureFlagRequest(reason="default-forward-feature-flag-name"),
        timeout=15,
    )
    entry = ForwardFeatureFlagNameRecord(
        name=response.feature_flag.name,
        status=response.result.status,
        description=normalize(response.feature_flag.description),
        reference_id=normalize(response.outcome.reference_id),
    )
    sinks: dict[str, ForwardFeatureFlagNameWriter] = {
        "work-order-calculation": ForwardFeatureFlagNameWorkOrderCalculation(channel),
        "consent-record-validation": ForwardFeatureFlagNameConsentRecordValidation(channel),
        "data-schema-approval": ForwardFeatureFlagNameDataSchemaApproval(channel),
    }
    for kind, sink in sinks.items():
        if kind != "work-order-calculation":
            continue
        await sink.push(entry)
