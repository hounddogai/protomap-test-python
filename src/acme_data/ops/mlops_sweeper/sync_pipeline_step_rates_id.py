"""Sync pipeline step rates id: reads acme.pipelines.v1.PipelineStepCalculationService/GetPipelineStepRates and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import preference_reporting_service_pb2 as customers_v1_preference_reporting_service_pb2
from acme.customers.v1 import (
    preference_reporting_service_pb2_grpc as customers_v1_preference_reporting_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_reporting_service_pb2 as labeling_v1_label_set_reporting_service_pb2
from acme.labeling.v1 import label_set_reporting_service_pb2_grpc as labeling_v1_label_set_reporting_service_pb2_grpc
from acme.merchandising.v1 import collection_query_service_pb2 as merchandising_v1_collection_query_service_pb2
from acme.merchandising.v1 import (
    collection_query_service_pb2_grpc as merchandising_v1_collection_query_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_run_validation_service_pb2 as pipelines_v1_pipeline_run_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_run_validation_service_pb2_grpc as pipelines_v1_pipeline_run_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import (
    pipeline_step_calculation_service_pb2 as pipelines_v1_pipeline_step_calculation_service_pb2,
)
from acme.pipelines.v1 import (
    pipeline_step_calculation_service_pb2_grpc as pipelines_v1_pipeline_step_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SyncPipelineStepRatesIdRecord:
    """What sync_pipeline_step_rates_id keeps of each GetPipelineStepRates response."""

    correlation_id: str
    pipeline_step_id: str
    name: str
    description: str


class SyncPipelineStepRatesIdSink(Protocol):
    """Where sync_pipeline_step_rates_id hands each record."""

    async def deliver(self, record: SyncPipelineStepRatesIdRecord) -> None: ...


class SyncPipelineStepRatesIdLabelSetReporting:
    """Passes records to acme.labeling.v1.LabelSetReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_reporting_service_pb2_grpc.LabelSetReportingServiceStub(channel)

    @retry_transient
    async def deliver(self, record: SyncPipelineStepRatesIdRecord) -> None:
        await self.stub.FetchLabelSetReport(
            labeling_v1_label_set_reporting_service_pb2.FetchLabelSetReportRequest(
                label_set_id=record.correlation_id,
            ),
            timeout=5,
        )


class SyncPipelineStepRatesIdPreferenceReporting:
    """Writes records to acme.customers.v1.PreferenceReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_preference_reporting_service_pb2_grpc.PreferenceReportingServiceStub(channel)

    @retry_transient
    async def deliver(self, record: SyncPipelineStepRatesIdRecord) -> None:
        await self.stub.SharePreferenceReport(
            customers_v1_preference_reporting_service_pb2.SharePreferenceReportRequest(
                details=customers_v1_preference_reporting_service_pb2.SharePreferenceReportRequest.Details(
                    template_id=record.pipeline_step_id,
                    channel=record.description,
                ),
                reason=record.correlation_id,
            ),
            timeout=5,
        )


class SyncPipelineStepRatesIdPipelineRunValidation:
    """Sends records to acme.pipelines.v1.PipelineRunValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_run_validation_service_pb2_grpc.PipelineRunValidationServiceStub(channel)

    async def deliver(self, record: SyncPipelineStepRatesIdRecord) -> None:
        await self.stub.LintPipelineRuns(
            pipelines_v1_pipeline_run_validation_service_pb2.LintPipelineRunsRequest(
                pipeline_run=pipelines_v1_pipelines_pb2.PipelineRun(subject=record.name),
                details=pipelines_v1_pipeline_run_validation_service_pb2.LintPipelineRunsRequest.Details(
                    locale=record.pipeline_step_id,
                ),
            ),
            timeout=5,
        )


class SyncPipelineStepRatesIdCollectionQuery:
    """Writes records to acme.merchandising.v1.CollectionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = merchandising_v1_collection_query_service_pb2_grpc.CollectionQueryServiceStub(channel)

    @retry_transient
    async def deliver(self, record: SyncPipelineStepRatesIdRecord) -> None:
        await self.stub.LookupCollection(
            merchandising_v1_collection_query_service_pb2.LookupCollectionRequest(
                collection_id=record.correlation_id,
            ),
            timeout=5,
        )


async def sync_pipeline_step_rates_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineStepCalculationService/GetPipelineStepRates and hands what it keeps to the
    sink of its kind.
    """
    origin = pipelines_v1_pipeline_step_calculation_service_pb2_grpc.PipelineStepCalculationServiceStub(channel)
    got = await origin.GetPipelineStepRates(
        pipelines_v1_pipeline_step_calculation_service_pb2.GetPipelineStepRatesRequest(pipeline_step_id="main-sync-pipeline-step-rates-id"),
        timeout=5,
    )
    row = SyncPipelineStepRatesIdRecord(
        correlation_id=normalize(got.result.correlation_id),
        pipeline_step_id=normalize(got.pipeline_step.pipeline_step_id),
        name=got.pipeline_step.name,
        description=got.pipeline_step.description,
    )
    sinks: dict[str, SyncPipelineStepRatesIdSink] = {
        "label-set-reporting": SyncPipelineStepRatesIdLabelSetReporting(channel),
        "preference-reporting": SyncPipelineStepRatesIdPreferenceReporting(channel),
        "pipeline-run-validation": SyncPipelineStepRatesIdPipelineRunValidation(channel),
        "collection-query": SyncPipelineStepRatesIdCollectionQuery(channel),
    }
    for kind, sink in sinks.items():
        if kind != "preference-reporting":
            continue
        await sink.deliver(row)
