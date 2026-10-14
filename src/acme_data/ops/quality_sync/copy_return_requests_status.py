"""Copy return requests status: reads acme.returns.v1.ReturnRequestQueryService/FindReturnRequests and hands what it
keeps to acme.modelregistry.v1.RegisteredModelValidationService.
"""

from __future__ import annotations

from dataclasses import dataclass

import grpc

from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2 as modelregistry_v1_registered_model_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_validation_service_pb2_grpc as modelregistry_v1_registered_model_validation_service_pb2_grpc,
)
from acme.returns.v1 import return_request_query_service_pb2 as returns_v1_return_request_query_service_pb2
from acme.returns.v1 import return_request_query_service_pb2_grpc as returns_v1_return_request_query_service_pb2_grpc


@dataclass(frozen=True)
class CopyReturnRequestsStatusRecord:
    """What copy_return_requests_status keeps of each FindReturnRequests response."""

    status: str
    message: str


class CopyReturnRequestsStatusRegisteredModelValidation:
    """Sends records to acme.modelregistry.v1.RegisteredModelValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_validation_service_pb2_grpc.RegisteredModelValidationServiceStub(
            channel,
        )

    async def send(self, record: CopyReturnRequestsStatusRecord) -> None:
        await self.stub.NormalizeRegisteredModel(
            modelregistry_v1_registered_model_validation_service_pb2.NormalizeRegisteredModelRequest(
                registered_model=modelregistry_v1_modelregistry_pb2.RegisteredModel(name=record.message),
                reason=record.status,
            ),
            timeout=30,
        )


async def copy_return_requests_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.returns.v1.ReturnRequestQueryService/FindReturnRequests and hands what it keeps to
    acme.modelregistry.v1.RegisteredModelValidationService.
    """
    upstream = returns_v1_return_request_query_service_pb2_grpc.ReturnRequestQueryServiceStub(channel)
    response = await upstream.FindReturnRequests(
        returns_v1_return_request_query_service_pb2.FindReturnRequestsRequest(order_by="live-copy-return-requests-status"),
        timeout=30,
    )
    row = CopyReturnRequestsStatusRecord(
        status=response.result.status,
        message=response.result.message,
    )
    await CopyReturnRequestsStatusRegisteredModelValidation(channel).send(row)
