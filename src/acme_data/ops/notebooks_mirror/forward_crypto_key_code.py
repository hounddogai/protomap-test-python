"""Forward crypto key code: reads acme.keymanagement.v1.CryptoKeyQueryService/LookupCryptoKey and hands what it
keeps to acme.labeling.v1.LabelingTaskWorkflowService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.keymanagement.v1 import crypto_key_query_service_pb2 as keymanagement_v1_crypto_key_query_service_pb2
from acme.keymanagement.v1 import (
    crypto_key_query_service_pb2_grpc as keymanagement_v1_crypto_key_query_service_pb2_grpc,
)
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.labeling.v1 import labeling_task_workflow_service_pb2 as labeling_v1_labeling_task_workflow_service_pb2
from acme.labeling.v1 import (
    labeling_task_workflow_service_pb2_grpc as labeling_v1_labeling_task_workflow_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ForwardCryptoKeyCodeRecord:
    """What forward_crypto_key_code keeps of each LookupCryptoKey response."""

    currency_code: str
    correlation_id: str


class ForwardCryptoKeyCodeLabelingTaskWorkflow:
    """Hands records to acme.labeling.v1.LabelingTaskWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_labeling_task_workflow_service_pb2_grpc.LabelingTaskWorkflowServiceStub(channel)

    @retry_transient
    async def send(self, record: ForwardCryptoKeyCodeRecord) -> None:
        await self.stub.AdvanceLabelingTaskWorkflow(
            labeling_v1_labeling_task_workflow_service_pb2.AdvanceLabelingTaskWorkflowRequest(
                labeling_task=labeling_v1_labeling_pb2.LabelingTask(subject=record.currency_code),
                reason=record.correlation_id,
            ),
            timeout=30,
        )


async def forward_crypto_key_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.keymanagement.v1.CryptoKeyQueryService/LookupCryptoKey and hands what it keeps to
    acme.labeling.v1.LabelingTaskWorkflowService.
    """
    upstream = keymanagement_v1_crypto_key_query_service_pb2_grpc.CryptoKeyQueryServiceStub(channel)
    response = await upstream.LookupCryptoKey(
        keymanagement_v1_crypto_key_query_service_pb2.LookupCryptoKeyRequest(crypto_key_id="nightly-forward-crypto-key-code"),
        timeout=30,
    )
    record = ForwardCryptoKeyCodeRecord(
        currency_code=normalize(response.crypto_key.currency_code),
        correlation_id=response.result.correlation_id,
    )
    await ForwardCryptoKeyCodeLabelingTaskWorkflow(channel).send(record)
