"""Route billing account code: reads acme.billing.v1.BillingAccountService/CreateBillingAccount and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.billing.v1 import billing_account_service_pb2 as billing_v1_billing_account_service_pb2
from acme.billing.v1 import billing_account_service_pb2_grpc as billing_v1_billing_account_service_pb2_grpc
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2
from acme.customers.v1 import household_validation_service_pb2 as customers_v1_household_validation_service_pb2
from acme.customers.v1 import (
    household_validation_service_pb2_grpc as customers_v1_household_validation_service_pb2_grpc,
)
from acme.labeling.v1 import label_set_approval_service_pb2 as labeling_v1_label_set_approval_service_pb2
from acme.labeling.v1 import label_set_approval_service_pb2_grpc as labeling_v1_label_set_approval_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class RouteBillingAccountCodeRecord:
    """What route_billing_account_code keeps of each CreateBillingAccount response."""

    currency_code: str
    message: str
    correlation_id: str


class RouteBillingAccountCodeSink(Protocol):
    """Where route_billing_account_code hands each record."""

    async def send(self, record: RouteBillingAccountCodeRecord) -> None: ...


class RouteBillingAccountCodeHouseholdValidation:
    """Hands records to acme.customers.v1.HouseholdValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_validation_service_pb2_grpc.HouseholdValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: RouteBillingAccountCodeRecord) -> None:
        await self.stub.ScoreHousehold(
            customers_v1_household_validation_service_pb2.ScoreHouseholdRequest(
                household=customers_v1_customers_pb2.Household(
                    parent_id=record.currency_code,
                    household_id=record.message,
                ),
            ),
            timeout=30,
        )


class RouteBillingAccountCodeLabelSetApproval:
    """Passes records to acme.labeling.v1.LabelSetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_approval_service_pb2_grpc.LabelSetApprovalServiceStub(channel)

    async def send(self, record: RouteBillingAccountCodeRecord) -> None:
        await self.stub.ApproveLabelSet(
            labeling_v1_label_set_approval_service_pb2.ApproveLabelSetRequest(
                label_set=labeling_v1_labeling_pb2.LabelSet(name=record.message),
            ),
            timeout=30,
        )


async def route_billing_account_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.billing.v1.BillingAccountService/CreateBillingAccount and hands what it keeps to the sink of its
    kind.
    """
    reader = billing_v1_billing_account_service_pb2_grpc.BillingAccountServiceStub(channel)
    got = await reader.CreateBillingAccount(
        billing_v1_billing_account_service_pb2.CreateBillingAccountRequest(request_id="main-route-billing-account-code"),
        timeout=30,
    )
    entry = RouteBillingAccountCodeRecord(
        currency_code=got.billing_account.currency_code,
        message=got.result.message,
        correlation_id=normalize(got.result.correlation_id),
    )
    await act_on_route_billing_account_code(channel, "label-set-approval", entry)


async def act_on_route_billing_account_code(
    channel: grpc.aio.Channel,
    kind: str,
    record: RouteBillingAccountCodeRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "household-validation": lambda: RouteBillingAccountCodeHouseholdValidation(channel).send(record),
        "label-set-approval": lambda: RouteBillingAccountCodeLabelSetApproval(channel).send(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
