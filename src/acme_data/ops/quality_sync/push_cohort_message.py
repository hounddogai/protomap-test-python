"""Push cohort message: reads acme.analytics.v1.CohortApprovalService/RejectCohort and hands what it keeps to the
sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import cohort_approval_service_pb2 as analytics_v1_cohort_approval_service_pb2
from acme.analytics.v1 import cohort_approval_service_pb2_grpc as analytics_v1_cohort_approval_service_pb2_grpc
from acme.anomalies.v1 import detector_query_service_pb2 as anomalies_v1_detector_query_service_pb2
from acme.anomalies.v1 import detector_query_service_pb2_grpc as anomalies_v1_detector_query_service_pb2_grpc
from acme.lending.v1 import loan_application_service_pb2 as lending_v1_loan_application_service_pb2
from acme.lending.v1 import loan_application_service_pb2_grpc as lending_v1_loan_application_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushCohortMessageRecord:
    """What push_cohort_message keeps of each RejectCohort response."""

    message: str
    reference_id: str
    result_message: str


class PushCohortMessageTarget(Protocol):
    """Where push_cohort_message hands each record."""

    async def forward(self, record: PushCohortMessageRecord) -> None: ...


class PushCohortMessageDetectorQuery:
    """Passes records to acme.anomalies.v1.DetectorQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_query_service_pb2_grpc.DetectorQueryServiceStub(channel)

    async def forward(self, record: PushCohortMessageRecord) -> None:
        await self.stub.SummarizeDetectors(
            anomalies_v1_detector_query_service_pb2.SummarizeDetectorsRequest(
                reason=record.reference_id,
            ),
            timeout=5,
        )


class PushCohortMessageLoanApplication:
    """Sends records to acme.lending.v1.LoanApplicationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = lending_v1_loan_application_service_pb2_grpc.LoanApplicationServiceStub(channel)

    @retry_transient
    async def forward(self, record: PushCohortMessageRecord) -> None:
        await self.stub.GetLoanApplication(
            lending_v1_loan_application_service_pb2.GetLoanApplicationRequest(
                loan_application_id=record.message,
            ),
            timeout=5,
        )


async def push_cohort_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.analytics.v1.CohortApprovalService/RejectCohort and hands what it keeps to the sink of its kind."""
    upstream = analytics_v1_cohort_approval_service_pb2_grpc.CohortApprovalServiceStub(channel)
    reply = await upstream.RejectCohort(
        analytics_v1_cohort_approval_service_pb2.RejectCohortRequest(reason="main-push-cohort-message"),
        timeout=5,
    )
    item = PushCohortMessageRecord(
        message=reply.outcome.message,
        reference_id=reply.outcome.reference_id,
        result_message=reply.result.message,
    )
    for sink in (
        PushCohortMessageDetectorQuery(channel),
        PushCohortMessageLoanApplication(channel),
    ):
        await sink.forward(item)
