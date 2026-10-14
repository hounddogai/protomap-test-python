"""Replay admission rates message: reads acme.admissions.v1.AdmissionCalculationService/GetAdmissionRates and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.admissions.v1 import admission_calculation_service_pb2 as admissions_v1_admission_calculation_service_pb2
from acme.admissions.v1 import (
    admission_calculation_service_pb2_grpc as admissions_v1_admission_calculation_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.learning.v1 import course_query_service_pb2 as learning_v1_course_query_service_pb2
from acme.learning.v1 import course_query_service_pb2_grpc as learning_v1_course_query_service_pb2_grpc
from acme.modelregistry.v1 import model_version_query_service_pb2 as modelregistry_v1_model_version_query_service_pb2
from acme.modelregistry.v1 import (
    model_version_query_service_pb2_grpc as modelregistry_v1_model_version_query_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import registered_model_service_pb2 as modelregistry_v1_registered_model_service_pb2
from acme.modelregistry.v1 import (
    registered_model_service_pb2_grpc as modelregistry_v1_registered_model_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ReplayAdmissionRatesMessageRecord:
    """What replay_admission_rates_message keeps of each GetAdmissionRates response."""

    message: str
    correlation_id: str
    kind: str


class ReplayAdmissionRatesMessageWriter(Protocol):
    """Where replay_admission_rates_message hands each record."""

    async def forward(self, record: ReplayAdmissionRatesMessageRecord) -> None: ...


class ReplayAdmissionRatesMessageCourseQuery:
    """Passes records to acme.learning.v1.CourseQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = learning_v1_course_query_service_pb2_grpc.CourseQueryServiceStub(channel)

    async def forward(self, record: ReplayAdmissionRatesMessageRecord) -> None:
        await self.stub.FindCourses(
            learning_v1_course_query_service_pb2.FindCoursesRequest(
                filter=learning_v1_course_query_service_pb2.FindCoursesRequest.Filter(region=record.correlation_id),
                order_by=record.message,
                page=common_v1_paging_pb2.PageRequest(page_token=record.kind),
            ),
            timeout=30,
        )


class ReplayAdmissionRatesMessageRegisteredModel:
    """Passes records to acme.modelregistry.v1.RegisteredModelService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_service_pb2_grpc.RegisteredModelServiceStub(channel)

    async def forward(self, record: ReplayAdmissionRatesMessageRecord) -> None:
        await self.stub.CloneRegisteredModel(
            modelregistry_v1_registered_model_service_pb2.CloneRegisteredModelRequest(
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(
                    registered_model_id=record.message,
                    code=record.kind,
                    name=record.correlation_id,
                ),
            ),
            timeout=30,
        )


class ReplayAdmissionRatesMessageModelVersionQuery:
    """Passes records to acme.modelregistry.v1.ModelVersionQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_query_service_pb2_grpc.ModelVersionQueryServiceStub(channel)

    @retry_transient
    async def forward(self, record: ReplayAdmissionRatesMessageRecord) -> None:
        await self.stub.CountModelVersions(
            modelregistry_v1_model_version_query_service_pb2.CountModelVersionsRequest(
                filter=modelregistry_v1_model_version_query_service_pb2.CountModelVersionsRequest.Filter(
                    region=record.message,
                    owner_id=record.kind,
                ),
            ),
            timeout=30,
        )


async def replay_admission_rates_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.admissions.v1.AdmissionCalculationService/GetAdmissionRates and hands what it keeps to the sink of
    its kind.
    """
    upstream = admissions_v1_admission_calculation_service_pb2_grpc.AdmissionCalculationServiceStub(channel)
    got = await upstream.GetAdmissionRates(
        admissions_v1_admission_calculation_service_pb2.GetAdmissionRatesRequest(admission_id="nightly-replay-admission-rates-message"),
        timeout=30,
    )
    record = ReplayAdmissionRatesMessageRecord(
        message=got.result.message,
        correlation_id=normalize(got.result.correlation_id),
        kind=got.admission.kind,
    )
    await act_on_replay_admission_rates_message(channel, "model-version-query", record)


async def act_on_replay_admission_rates_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: ReplayAdmissionRatesMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "course-query": lambda: ReplayAdmissionRatesMessageCourseQuery(channel).forward(record),
        "registered-model": lambda: ReplayAdmissionRatesMessageRegisteredModel(channel).forward(record),
        "model-version-query": lambda: ReplayAdmissionRatesMessageModelVersionQuery(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
