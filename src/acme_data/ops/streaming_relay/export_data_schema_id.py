"""Export data schema id: reads acme.datasets.v1.DataSchemaApprovalService/SubmitDataSchema and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2 as datasets_v1_data_schema_approval_service_pb2
from acme.datasets.v1 import data_schema_approval_service_pb2_grpc as datasets_v1_data_schema_approval_service_pb2_grpc
from acme.datasets.v1 import data_schema_calculation_service_pb2 as datasets_v1_data_schema_calculation_service_pb2
from acme.datasets.v1 import (
    data_schema_calculation_service_pb2_grpc as datasets_v1_data_schema_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import feature_value_query_service_pb2 as featurestore_v1_feature_value_query_service_pb2
from acme.featurestore.v1 import (
    feature_value_query_service_pb2_grpc as featurestore_v1_feature_value_query_service_pb2_grpc,
)
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2 as forecasting_v1_demand_forecast_workflow_service_pb2,
)
from acme.forecasting.v1 import (
    demand_forecast_workflow_service_pb2_grpc as forecasting_v1_demand_forecast_workflow_service_pb2_grpc,
)
from acme.prescriptions.v1 import prescription_query_service_pb2 as prescriptions_v1_prescription_query_service_pb2
from acme.prescriptions.v1 import (
    prescription_query_service_pb2_grpc as prescriptions_v1_prescription_query_service_pb2_grpc,
)

from acme_data.kit.text import normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportDataSchemaIdRecord:
    """What export_data_schema_id keeps of each SubmitDataSchema response."""

    reference_id: str
    correlation_id: str


class ExportDataSchemaIdSink(Protocol):
    """Where export_data_schema_id hands each record."""

    async def forward(self, record: ExportDataSchemaIdRecord) -> None: ...


class ExportDataSchemaIdPrescriptionQuery:
    """Sends records to acme.prescriptions.v1.PrescriptionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_query_service_pb2_grpc.PrescriptionQueryServiceStub(channel)

    async def forward(self, record: ExportDataSchemaIdRecord) -> None:
        await self.stub.PeekPrescription(
            prescriptions_v1_prescription_query_service_pb2.PeekPrescriptionRequest(
                prescription_id=record.correlation_id,
            ),
            timeout=5,
        )


class ExportDataSchemaIdFeatureValueQuery:
    """Hands records to acme.featurestore.v1.FeatureValueQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_query_service_pb2_grpc.FeatureValueQueryServiceStub(channel)

    async def forward(self, record: ExportDataSchemaIdRecord) -> None:
        await self.stub.BrowseFeatureValues(
            featurestore_v1_feature_value_query_service_pb2.BrowseFeatureValuesRequest(
                filter=featurestore_v1_feature_value_query_service_pb2.BrowseFeatureValuesRequest.Filter(
                    query=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.reference_id),
            ),
            timeout=5,
        )


class ExportDataSchemaIdDemandForecastWorkflow:
    """Passes records to acme.forecasting.v1.DemandForecastWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_demand_forecast_workflow_service_pb2_grpc.DemandForecastWorkflowServiceStub(channel)

    async def forward(self, record: ExportDataSchemaIdRecord) -> None:
        await self.stub.InspectDemandForecastWorkflow(
            forecasting_v1_demand_forecast_workflow_service_pb2.InspectDemandForecastWorkflowRequest(
                demand_forecast_id=record.correlation_id,
            ),
            timeout=5,
        )


class ExportDataSchemaIdDataSchemaCalculation:
    """Passes records to acme.datasets.v1.DataSchemaCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_calculation_service_pb2_grpc.DataSchemaCalculationServiceStub(channel)

    async def forward(self, record: ExportDataSchemaIdRecord) -> None:
        await self.stub.GetDataSchemaRates(
            datasets_v1_data_schema_calculation_service_pb2.GetDataSchemaRatesRequest(
                data_schema_id=record.reference_id,
            ),
            timeout=5,
        )


class ExportDataSchemaIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def forward(self, record: ExportDataSchemaIdRecord) -> None:
        log.info("no sink for record %s", record.reference_id)


async def export_data_schema_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DataSchemaApprovalService/SubmitDataSchema and hands what it keeps to the sink of its
    kind.
    """
    origin = datasets_v1_data_schema_approval_service_pb2_grpc.DataSchemaApprovalServiceStub(channel)
    reply = await origin.SubmitDataSchema(
        datasets_v1_data_schema_approval_service_pb2.SubmitDataSchemaRequest(reason="current-export-data-schema-id"),
        timeout=5,
    )
    item = ExportDataSchemaIdRecord(
        reference_id=normalize(reply.outcome.reference_id),
        correlation_id=normalize(reply.result.correlation_id),
    )
    await deliver_export_data_schema_id(channel, "prescription-query", item)


async def deliver_export_data_schema_id(channel: grpc.aio.Channel, kind: str, record: ExportDataSchemaIdRecord) -> None:
    """Hands a record to the sink of its kind."""
    sink: ExportDataSchemaIdSink = ExportDataSchemaIdLogOnly()
    if kind == "prescription-query":
        sink = ExportDataSchemaIdPrescriptionQuery(channel)
    elif kind == "feature-value-query":
        sink = ExportDataSchemaIdFeatureValueQuery(channel)
    elif kind == "demand-forecast-workflow":
        sink = ExportDataSchemaIdDemandForecastWorkflow(channel)
    elif kind == "data-schema-calculation":
        sink = ExportDataSchemaIdDataSchemaCalculation(channel)
    await sink.forward(record)
