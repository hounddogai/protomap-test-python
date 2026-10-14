"""Route data schema id: reads acme.datasets.v1.DataSchemaCalculationService/QuoteDataSchema and hands what it keeps
to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datasets.v1 import data_schema_calculation_service_pb2 as datasets_v1_data_schema_calculation_service_pb2
from acme.datasets.v1 import (
    data_schema_calculation_service_pb2_grpc as datasets_v1_data_schema_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2 as featurestore_v1_feature_value_validation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2_grpc as featurestore_v1_feature_value_validation_service_pb2_grpc,
)
from acme.featurestore.v1 import featurestore_pb2 as featurestore_v1_featurestore_pb2
from acme.insurance.v1 import policy_query_service_pb2 as insurance_v1_policy_query_service_pb2
from acme.insurance.v1 import policy_query_service_pb2_grpc as insurance_v1_policy_query_service_pb2_grpc
from acme.timekeeping.v1 import timesheet_service_pb2 as timekeeping_v1_timesheet_service_pb2
from acme.timekeeping.v1 import timesheet_service_pb2_grpc as timekeeping_v1_timesheet_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class RouteDataSchemaIdRecord:
    """What route_data_schema_id keeps of each QuoteDataSchema response."""

    parent_id: str
    data_schema_id: str
    name: str


class RouteDataSchemaIdDestination(Protocol):
    """Where route_data_schema_id hands each record."""

    async def apply(self, record: RouteDataSchemaIdRecord) -> None: ...


class RouteDataSchemaIdFeatureValueValidation:
    """Passes records to acme.featurestore.v1.FeatureValueValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_validation_service_pb2_grpc.FeatureValueValidationServiceStub(channel)

    async def apply(self, record: RouteDataSchemaIdRecord) -> None:
        await self.stub.ScoreFeatureValue(
            featurestore_v1_feature_value_validation_service_pb2.ScoreFeatureValueRequest(
                details=featurestore_v1_feature_value_validation_service_pb2.ScoreFeatureValueRequest.Details(
                    currency_code=record.data_schema_id,
                ),
                feature_value=featurestore_v1_featurestore_pb2.FeatureValue(correlation_id=record.name),
            ),
            timeout=30,
        )


class RouteDataSchemaIdPolicyQuery:
    """Sends records to acme.insurance.v1.PolicyQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = insurance_v1_policy_query_service_pb2_grpc.PolicyQueryServiceStub(channel)

    async def apply(self, record: RouteDataSchemaIdRecord) -> None:
        await self.stub.SuggestPolicies(
            insurance_v1_policy_query_service_pb2.SuggestPoliciesRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.data_schema_id),
                filter=insurance_v1_policy_query_service_pb2.SuggestPoliciesRequest.Filter(query=record.parent_id),
            ),
            timeout=30,
        )


class RouteDataSchemaIdTimesheet:
    """Sends records to acme.timekeeping.v1.TimesheetService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = timekeeping_v1_timesheet_service_pb2_grpc.TimesheetServiceStub(channel)

    async def apply(self, record: RouteDataSchemaIdRecord) -> None:
        await self.stub.DeleteTimesheet(
            timekeeping_v1_timesheet_service_pb2.DeleteTimesheetRequest(
                etag=record.data_schema_id,
                timesheet_id=record.parent_id,
            ),
            timeout=30,
        )


async def route_data_schema_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.datasets.v1.DataSchemaCalculationService/QuoteDataSchema and hands what it keeps to the sink of
    its kind.
    """
    origin = datasets_v1_data_schema_calculation_service_pb2_grpc.DataSchemaCalculationServiceStub(channel)
    got = await origin.QuoteDataSchema(
        datasets_v1_data_schema_calculation_service_pb2.QuoteDataSchemaRequest(reason="current-route-data-schema-id"),
        timeout=30,
    )
    entry = RouteDataSchemaIdRecord(
        parent_id=got.data_schema.parent_id,
        data_schema_id=normalize(got.data_schema.data_schema_id),
        name=got.data_schema.name,
    )
    await act_on_route_data_schema_id(channel, "timesheet", entry)


async def act_on_route_data_schema_id(channel: grpc.aio.Channel, kind: str, record: RouteDataSchemaIdRecord) -> None:
    """Runs the action registered for kind."""
    actions = {
        "feature-value-validation": lambda: RouteDataSchemaIdFeatureValueValidation(channel).apply(record),
        "policy-query": lambda: RouteDataSchemaIdPolicyQuery(channel).apply(record),
        "timesheet": lambda: RouteDataSchemaIdTimesheet(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
