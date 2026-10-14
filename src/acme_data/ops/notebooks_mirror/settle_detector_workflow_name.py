"""Settle detector workflow name: reads acme.anomalies.v1.DetectorWorkflowService/CancelDetectorWorkflow and hands
what it keeps to acme.datahub.v1.DataShareWorkflowService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.anomalies.v1 import detector_workflow_service_pb2 as anomalies_v1_detector_workflow_service_pb2
from acme.anomalies.v1 import detector_workflow_service_pb2_grpc as anomalies_v1_detector_workflow_service_pb2_grpc
from acme.datahub.v1 import data_share_workflow_service_pb2 as datahub_v1_data_share_workflow_service_pb2
from acme.datahub.v1 import data_share_workflow_service_pb2_grpc as datahub_v1_data_share_workflow_service_pb2_grpc
from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2


@dataclass(frozen=True)
class SettleDetectorWorkflowNameRecord:
    """What settle_detector_workflow_name keeps of each CancelDetectorWorkflow response."""

    name: str
    status: str
    reference_id: str


class SettleDetectorWorkflowNameDataShareWorkflow:
    """Writes records to acme.datahub.v1.DataShareWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_workflow_service_pb2_grpc.DataShareWorkflowServiceStub(channel)

    async def write(self, record: SettleDetectorWorkflowNameRecord) -> None:
        await self.stub.StartDataShareWorkflow(
            datahub_v1_data_share_workflow_service_pb2.StartDataShareWorkflowRequest(
                data_share=datahub_v1_datahub_pb2.DataShare(number=record.name),
                data_share_id=record.reference_id,
            ),
            timeout=15,
        )


async def settle_detector_workflow_name(channel: grpc.aio.Channel) -> None:
    """Reads acme.anomalies.v1.DetectorWorkflowService/CancelDetectorWorkflow and hands what it keeps to
    acme.datahub.v1.DataShareWorkflowService.
    """
    upstream = anomalies_v1_detector_workflow_service_pb2_grpc.DetectorWorkflowServiceStub(channel)
    reply = await upstream.CancelDetectorWorkflow(
        anomalies_v1_detector_workflow_service_pb2.CancelDetectorWorkflowRequest(detector_id="primary-settle-detector-workflow-name"),
        timeout=15,
    )
    row = SettleDetectorWorkflowNameRecord(
        name=reply.detector.name,
        status=reply.outcome.status,
        reference_id=reply.outcome.reference_id,
    )
    await SettleDetectorWorkflowNameDataShareWorkflow(channel).write(row)
