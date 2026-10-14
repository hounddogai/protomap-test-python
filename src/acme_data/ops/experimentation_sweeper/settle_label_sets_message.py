"""Settle label sets message: reads acme.labeling.v1.LabelSetSyncService/SyncLabelSets and hands what it keeps to
acme.datasets.v1.DataSchemaWorkflowService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.datasets.v1 import data_schema_workflow_service_pb2 as datasets_v1_data_schema_workflow_service_pb2
from acme.datasets.v1 import data_schema_workflow_service_pb2_grpc as datasets_v1_data_schema_workflow_service_pb2_grpc
from acme.labeling.v1 import label_set_sync_service_pb2 as labeling_v1_label_set_sync_service_pb2
from acme.labeling.v1 import label_set_sync_service_pb2_grpc as labeling_v1_label_set_sync_service_pb2_grpc


@dataclass(frozen=True)
class SettleLabelSetsMessageRecord:
    """What settle_label_sets_message keeps of each SyncLabelSets response."""

    message: str
    result_message: str
    reference_id: str


class SettleLabelSetsMessageDataSchemaWorkflow:
    """Hands records to acme.datasets.v1.DataSchemaWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_data_schema_workflow_service_pb2_grpc.DataSchemaWorkflowServiceStub(channel)

    async def forward(self, record: SettleLabelSetsMessageRecord) -> None:
        await self.stub.CancelDataSchemaWorkflow(
            datasets_v1_data_schema_workflow_service_pb2.CancelDataSchemaWorkflowRequest(
                reason=record.message,
                details=datasets_v1_data_schema_workflow_service_pb2.CancelDataSchemaWorkflowRequest.Details(
                    step=record.reference_id,
                ),
            ),
            timeout=15,
        )


async def settle_label_sets_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelSetSyncService/SyncLabelSets and hands what it keeps to
    acme.datasets.v1.DataSchemaWorkflowService.
    """
    reader = labeling_v1_label_set_sync_service_pb2_grpc.LabelSetSyncServiceStub(channel)
    found = await reader.SyncLabelSets(
        labeling_v1_label_set_sync_service_pb2.SyncLabelSetsRequest(reason="nightly-settle-label-sets-message"),
        timeout=15,
    )
    row = SettleLabelSetsMessageRecord(
        message=found.outcome.message,
        result_message=found.result.message,
        reference_id=found.outcome.reference_id,
    )
    await SettleLabelSetsMessageDataSchemaWorkflow(channel).forward(row)
