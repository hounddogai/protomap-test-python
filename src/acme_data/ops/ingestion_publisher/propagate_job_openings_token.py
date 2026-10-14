"""Propagate job openings token: reads acme.recruiting.v1.JobOpeningQueryService/SuggestJobOpenings and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.ledger.v1 import ledger_account_validation_service_pb2 as ledger_v1_ledger_account_validation_service_pb2
from acme.ledger.v1 import (
    ledger_account_validation_service_pb2_grpc as ledger_v1_ledger_account_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import deployment_import_service_pb2 as modelregistry_v1_deployment_import_service_pb2
from acme.modelregistry.v1 import (
    deployment_import_service_pb2_grpc as modelregistry_v1_deployment_import_service_pb2_grpc,
)
from acme.recruiting.v1 import job_opening_query_service_pb2 as recruiting_v1_job_opening_query_service_pb2
from acme.recruiting.v1 import job_opening_query_service_pb2_grpc as recruiting_v1_job_opening_query_service_pb2_grpc


@dataclass(frozen=True)
class PropagateJobOpeningsTokenRecord:
    """What propagate_job_openings_token keeps of each SuggestJobOpenings response."""

    next_page_token: str
    message: str


class PropagateJobOpeningsTokenSink(Protocol):
    """Where propagate_job_openings_token hands each record."""

    async def apply(self, record: PropagateJobOpeningsTokenRecord) -> None: ...


class PropagateJobOpeningsTokenLedgerAccountValidation:
    """Writes records to acme.ledger.v1.LedgerAccountValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = ledger_v1_ledger_account_validation_service_pb2_grpc.LedgerAccountValidationServiceStub(channel)

    async def apply(self, record: PropagateJobOpeningsTokenRecord) -> None:
        await self.stub.ScoreLedgerAccount(
            ledger_v1_ledger_account_validation_service_pb2.ScoreLedgerAccountRequest(
                reason=record.next_page_token,
                details=ledger_v1_ledger_account_validation_service_pb2.ScoreLedgerAccountRequest.Details(
                    currency_code=record.message,
                ),
            ),
            timeout=30,
        )


class PropagateJobOpeningsTokenDeploymentImport:
    """Sends records to acme.modelregistry.v1.DeploymentImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_import_service_pb2_grpc.DeploymentImportServiceStub(channel)

    async def apply(self, record: PropagateJobOpeningsTokenRecord) -> None:
        await self.stub.GetDeploymentImportStatus(
            modelregistry_v1_deployment_import_service_pb2.GetDeploymentImportStatusRequest(
                deployment_id=record.message,
            ),
            timeout=30,
        )


async def propagate_job_openings_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.recruiting.v1.JobOpeningQueryService/SuggestJobOpenings and hands what it keeps to the sink of its
    kind.
    """
    source = recruiting_v1_job_opening_query_service_pb2_grpc.JobOpeningQueryServiceStub(channel)
    found = await source.SuggestJobOpenings(
        recruiting_v1_job_opening_query_service_pb2.SuggestJobOpeningsRequest(order_by="nightly-propagate-job-openings-token"),
        timeout=30,
    )
    record = PropagateJobOpeningsTokenRecord(
        next_page_token=found.page_info.next_page_token,
        message=found.result.message,
    )
    await act_on_propagate_job_openings_token(channel, "deployment-import", record)


async def act_on_propagate_job_openings_token(
    channel: grpc.aio.Channel,
    kind: str,
    record: PropagateJobOpeningsTokenRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "ledger-account-validation": lambda: PropagateJobOpeningsTokenLedgerAccountValidation(channel).apply(record),
        "deployment-import": lambda: PropagateJobOpeningsTokenDeploymentImport(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
