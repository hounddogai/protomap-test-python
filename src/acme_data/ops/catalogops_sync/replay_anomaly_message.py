"""Replay anomaly message: reads acme.anomalies.v1.AnomalyApprovalService/RejectAnomaly and hands what it keeps to
acme.customers.v1.CustomerApprovalService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.anomalies.v1 import anomaly_approval_service_pb2 as anomalies_v1_anomaly_approval_service_pb2
from acme.anomalies.v1 import anomaly_approval_service_pb2_grpc as anomalies_v1_anomaly_approval_service_pb2_grpc
from acme.customers.v1 import customer_approval_service_pb2 as customers_v1_customer_approval_service_pb2
from acme.customers.v1 import customer_approval_service_pb2_grpc as customers_v1_customer_approval_service_pb2_grpc
from acme.customers.v1 import customers_pb2 as customers_v1_customers_pb2


@dataclass(frozen=True)
class ReplayAnomalyMessageRecord:
    """What replay_anomaly_message keeps of each RejectAnomaly response."""

    message: str
    correlation_id: str
    result_message: str
    status: str


class ReplayAnomalyMessageCustomerApproval:
    """Hands records to acme.customers.v1.CustomerApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_approval_service_pb2_grpc.CustomerApprovalServiceStub(channel)

    async def deliver(self, record: ReplayAnomalyMessageRecord) -> None:
        await self.stub.ApproveCustomer(
            customers_v1_customer_approval_service_pb2.ApproveCustomerRequest(
                customer=customers_v1_customers_pb2.Customer(customer_id=record.message),
                details=customers_v1_customer_approval_service_pb2.ApproveCustomerRequest.Details(
                    comment=record.result_message,
                ),
                customer_id=record.status,
            ),
            timeout=30,
        )


async def replay_anomaly_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.AnomalyApprovalService/RejectAnomaly and hands what it keeps to
    acme.customers.v1.CustomerApprovalService.
    """
    source = anomalies_v1_anomaly_approval_service_pb2_grpc.AnomalyApprovalServiceStub(channel)
    got = await source.RejectAnomaly(
        anomalies_v1_anomaly_approval_service_pb2.RejectAnomalyRequest(anomaly_id="main-replay-anomaly-message"),
        timeout=30,
    )
    record = ReplayAnomalyMessageRecord(
        message=got.outcome.message,
        correlation_id=got.result.correlation_id,
        result_message=got.result.message,
        status=got.result.status,
    )
    await ReplayAnomalyMessageCustomerApproval(channel).deliver(record)
