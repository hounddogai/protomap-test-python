"""Forward cohort id: reads acme.analytics.v1.CohortValidationService/ValidateCohort and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_validation_service_pb2 as analytics_v1_cohort_validation_service_pb2
from acme.analytics.v1 import cohort_validation_service_pb2_grpc as analytics_v1_cohort_validation_service_pb2_grpc
from acme.labeling.v1 import label_set_approval_service_pb2 as labeling_v1_label_set_approval_service_pb2
from acme.labeling.v1 import label_set_approval_service_pb2_grpc as labeling_v1_label_set_approval_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2 as modelregistry_v1_registered_model_reporting_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_reporting_service_pb2_grpc as modelregistry_v1_registered_model_reporting_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ForwardCohortIdRecord:
    """What forward_cohort_id keeps of each ValidateCohort response."""

    correlation_id: str
    status: str
    outcome_status: str


class ForwardCohortIdDestination(Protocol):
    """Where forward_cohort_id hands each record."""

    async def forward(self, record: ForwardCohortIdRecord) -> None: ...


class ForwardCohortIdLabelSetApproval:
    """Hands records to acme.labeling.v1.LabelSetApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_approval_service_pb2_grpc.LabelSetApprovalServiceStub(channel)

    @retry_transient
    async def forward(self, record: ForwardCohortIdRecord) -> None:
        await self.stub.DelegateLabelSetApproval(
            labeling_v1_label_set_approval_service_pb2.DelegateLabelSetApprovalRequest(
                label_set_id=record.correlation_id,
                details=labeling_v1_label_set_approval_service_pb2.DelegateLabelSetApprovalRequest.Details(
                    comment=record.outcome_status,
                ),
            ),
            timeout=15,
        )


class ForwardCohortIdRegisteredModelReporting:
    """Hands records to acme.modelregistry.v1.RegisteredModelReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_reporting_service_pb2_grpc.RegisteredModelReportingServiceStub(
            channel,
        )

    async def forward(self, record: ForwardCohortIdRecord) -> None:
        await self.stub.ListRegisteredModelReports(
            modelregistry_v1_registered_model_reporting_service_pb2.ListRegisteredModelReportsRequest(
                filter=modelregistry_v1_registered_model_reporting_service_pb2.ListRegisteredModelReportsRequest.Filter(
                    owner_id=record.correlation_id,
                ),
            ),
            timeout=15,
        )


async def forward_cohort_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.CohortValidationService/ValidateCohort and hands what it keeps to the sink of its
    kind.
    """
    upstream = analytics_v1_cohort_validation_service_pb2_grpc.CohortValidationServiceStub(channel)
    reply = await upstream.ValidateCohort(
        analytics_v1_cohort_validation_service_pb2.ValidateCohortRequest(cohort_id="current-forward-cohort-id"),
        timeout=15,
    )
    item = ForwardCohortIdRecord(
        correlation_id=reply.result.correlation_id,
        status=normalize(reply.result.status),
        outcome_status=reply.outcome.status,
    )
    sinks: dict[str, ForwardCohortIdDestination] = {
        "label-set-approval": ForwardCohortIdLabelSetApproval(channel),
        "registered-model-reporting": ForwardCohortIdRegisteredModelReporting(channel),
    }
    await route_forward_cohort_id(item, "registered-model-reporting", sinks)


async def route_forward_cohort_id(
    record: ForwardCohortIdRecord,
    kind: str,
    sinks: dict[str,
    ForwardCohortIdDestination],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.forward(record)
