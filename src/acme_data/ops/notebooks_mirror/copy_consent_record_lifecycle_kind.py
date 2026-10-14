"""Copy consent record lifecycle kind: reads
acme.customers.v1.ConsentRecordLifecycleService/GetConsentRecordLifecycle and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.customers.v1 import consent_record_lifecycle_service_pb2 as customers_v1_consent_record_lifecycle_service_pb2
from acme.customers.v1 import (
    consent_record_lifecycle_service_pb2_grpc as customers_v1_consent_record_lifecycle_service_pb2_grpc,
)
from acme.datasets.v1 import dataset_query_service_pb2 as datasets_v1_dataset_query_service_pb2
from acme.datasets.v1 import dataset_query_service_pb2_grpc as datasets_v1_dataset_query_service_pb2_grpc
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2 as pipelines_v1_pipeline_lifecycle_service_pb2
from acme.pipelines.v1 import pipeline_lifecycle_service_pb2_grpc as pipelines_v1_pipeline_lifecycle_service_pb2_grpc


@dataclass(frozen=True)
class CopyConsentRecordLifecycleKindRecord:
    """What copy_consent_record_lifecycle_kind keeps of each GetConsentRecordLifecycle response."""

    kind: str
    status: str
    source: str


class CopyConsentRecordLifecycleKindWriter(Protocol):
    """Where copy_consent_record_lifecycle_kind hands each record."""

    async def push(self, record: CopyConsentRecordLifecycleKindRecord) -> None: ...


class CopyConsentRecordLifecycleKindDatasetQuery:
    """Passes records to acme.datasets.v1.DatasetQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_query_service_pb2_grpc.DatasetQueryServiceStub(channel)

    async def push(self, record: CopyConsentRecordLifecycleKindRecord) -> None:
        await self.stub.LookupDataset(
            datasets_v1_dataset_query_service_pb2.LookupDatasetRequest(
                dataset_id=record.status,
            ),
            timeout=30,
        )


class CopyConsentRecordLifecycleKindPipelineLifecycle:
    """Writes records to acme.pipelines.v1.PipelineLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_lifecycle_service_pb2_grpc.PipelineLifecycleServiceStub(channel)

    async def push(self, record: CopyConsentRecordLifecycleKindRecord) -> None:
        await self.stub.SchedulePipelineExpiry(
            pipelines_v1_pipeline_lifecycle_service_pb2.SchedulePipelineExpiryRequest(
                details=pipelines_v1_pipeline_lifecycle_service_pb2.SchedulePipelineExpiryRequest.Details(
                    step=record.status,
                ),
            ),
            timeout=30,
        )


async def copy_consent_record_lifecycle_kind(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.ConsentRecordLifecycleService/GetConsentRecordLifecycle and hands what it keeps to
    the sink of its kind.
    """
    source = customers_v1_consent_record_lifecycle_service_pb2_grpc.ConsentRecordLifecycleServiceStub(channel)
    found = await source.GetConsentRecordLifecycle(
        customers_v1_consent_record_lifecycle_service_pb2.GetConsentRecordLifecycleRequest(consent_record_id="default-copy-consent-record-lifecycle-kind"),
        timeout=30,
    )
    row = CopyConsentRecordLifecycleKindRecord(
        kind=found.consent_record.kind,
        status=found.result.status,
        source=found.consent_record.source,
    )
    sinks: dict[str, CopyConsentRecordLifecycleKindWriter] = {
        "dataset-query": CopyConsentRecordLifecycleKindDatasetQuery(channel),
        "pipeline-lifecycle": CopyConsentRecordLifecycleKindPipelineLifecycle(channel),
    }
    sink = sinks.get(os.environ.get("COPY_CONSENT_RECORD_LIFECYCLE_KIND_TARGET", ""))
    if sink is None:
        return
    await sink.push(row)
