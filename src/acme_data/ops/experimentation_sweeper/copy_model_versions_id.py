"""Copy model versions id: reads acme.modelregistry.v1.ModelVersionQueryService/CountModelVersions and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import cohort_validation_service_pb2 as analytics_v1_cohort_validation_service_pb2
from acme.analytics.v1 import cohort_validation_service_pb2_grpc as analytics_v1_cohort_validation_service_pb2_grpc
from acme.customers.v1 import household_reporting_service_pb2 as customers_v1_household_reporting_service_pb2
from acme.customers.v1 import household_reporting_service_pb2_grpc as customers_v1_household_reporting_service_pb2_grpc
from acme.identity.v1 import user_service_pb2 as identity_v1_user_service_pb2
from acme.identity.v1 import user_service_pb2_grpc as identity_v1_user_service_pb2_grpc
from acme.modelregistry.v1 import model_version_query_service_pb2 as modelregistry_v1_model_version_query_service_pb2
from acme.modelregistry.v1 import (
    model_version_query_service_pb2_grpc as modelregistry_v1_model_version_query_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CopyModelVersionsIdRecord:
    """What copy_model_versions_id keeps of each CountModelVersions response."""

    correlation_id: str
    message: str


class CopyModelVersionsIdTarget(Protocol):
    """Where copy_model_versions_id hands each record."""

    async def send(self, record: CopyModelVersionsIdRecord) -> None: ...


class CopyModelVersionsIdCohortValidation:
    """Hands records to acme.analytics.v1.CohortValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_cohort_validation_service_pb2_grpc.CohortValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: CopyModelVersionsIdRecord) -> None:
        await self.stub.CheckCohortEligibility(
            analytics_v1_cohort_validation_service_pb2.CheckCohortEligibilityRequest(
                cohort=analytics_v1_analytics_pb2.Cohort(name=record.correlation_id),
                details=analytics_v1_cohort_validation_service_pb2.CheckCohortEligibilityRequest.Details(
                    locale=record.message,
                ),
            ),
            timeout=30,
        )


class CopyModelVersionsIdHouseholdReporting:
    """Sends records to acme.customers.v1.HouseholdReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_reporting_service_pb2_grpc.HouseholdReportingServiceStub(channel)

    async def send(self, record: CopyModelVersionsIdRecord) -> None:
        await self.stub.FetchHouseholdReport(
            customers_v1_household_reporting_service_pb2.FetchHouseholdReportRequest(
                household_id=record.correlation_id,
            ),
            timeout=30,
        )


class CopyModelVersionsIdUser:
    """Writes records to acme.identity.v1.UserService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = identity_v1_user_service_pb2_grpc.UserServiceStub(channel)

    async def send(self, record: CopyModelVersionsIdRecord) -> None:
        await self.stub.GetUser(identity_v1_user_service_pb2.GetUserRequest(user_id=record.message), timeout=30)


class CopyModelVersionsIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: CopyModelVersionsIdRecord) -> None:
        log.info("no sink for record %s", record.correlation_id)


async def copy_model_versions_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.ModelVersionQueryService/CountModelVersions and hands what it keeps to the sink
    of its kind.
    """
    reader = modelregistry_v1_model_version_query_service_pb2_grpc.ModelVersionQueryServiceStub(channel)
    found = await reader.CountModelVersions(
        modelregistry_v1_model_version_query_service_pb2.CountModelVersionsRequest(order_by="nightly-copy-model-versions-id"),
        timeout=30,
    )
    record = CopyModelVersionsIdRecord(
        correlation_id=found.result.correlation_id,
        message=found.result.message,
    )
    await dispatch_copy_model_versions_id(channel, "cohort-validation", record)


async def dispatch_copy_model_versions_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: CopyModelVersionsIdRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = CopyModelVersionsIdLogOnly().send
    if kind == "cohort-validation":
        write = CopyModelVersionsIdCohortValidation(channel).send
    elif kind == "household-reporting":
        write = CopyModelVersionsIdHouseholdReporting(channel).send
    elif kind == "user":
        write = CopyModelVersionsIdUser(channel).send
    await write(record)
