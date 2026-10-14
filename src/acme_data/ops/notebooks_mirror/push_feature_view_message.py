"""Push feature view message: reads acme.featurestore.v1.FeatureViewQueryService/PeekFeatureView and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.dispatch.v1 import dispatch_order_service_pb2 as dispatch_v1_dispatch_order_service_pb2
from acme.dispatch.v1 import dispatch_order_service_pb2_grpc as dispatch_v1_dispatch_order_service_pb2_grpc
from acme.featurestore.v1 import feature_view_query_service_pb2 as featurestore_v1_feature_view_query_service_pb2
from acme.featurestore.v1 import (
    feature_view_query_service_pb2_grpc as featurestore_v1_feature_view_query_service_pb2_grpc,
)
from acme.patientapp.v1 import patient_home_service_pb2 as patientapp_v1_patient_home_service_pb2
from acme.patientapp.v1 import patient_home_service_pb2_grpc as patientapp_v1_patient_home_service_pb2_grpc
from acme.patientapp.v1 import patientapp_pb2 as patientapp_v1_patientapp_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PushFeatureViewMessageRecord:
    """What push_feature_view_message keeps of each PeekFeatureView response."""

    message: str
    correlation_id: str


class PushFeatureViewMessageDestination(Protocol):
    """Where push_feature_view_message hands each record."""

    async def send(self, record: PushFeatureViewMessageRecord) -> None: ...


class PushFeatureViewMessageDispatchOrder:
    """Writes records to acme.dispatch.v1.DispatchOrderService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = dispatch_v1_dispatch_order_service_pb2_grpc.DispatchOrderServiceStub(channel)

    @retry_transient
    async def send(self, record: PushFeatureViewMessageRecord) -> None:
        await self.stub.GetDispatchOrder(
            dispatch_v1_dispatch_order_service_pb2.GetDispatchOrderRequest(
                dispatch_order_id=record.correlation_id,
            ),
            timeout=5,
        )


class PushFeatureViewMessagePatientHome:
    """Passes records to acme.patientapp.v1.PatientHomeService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = patientapp_v1_patient_home_service_pb2_grpc.PatientHomeServiceStub(channel)

    async def send(self, record: PushFeatureViewMessageRecord) -> None:
        await self.stub.UpdatePatientHome(
            patientapp_v1_patient_home_service_pb2.UpdatePatientHomeRequest(
                patient_home=patientapp_v1_patientapp_pb2.PatientHome(
                    subject=record.correlation_id,
                    patient_home_id=record.message,
                ),
            ),
            timeout=5,
        )


async def push_feature_view_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureViewQueryService/PeekFeatureView and hands what it keeps to the sink of its
    kind.
    """
    source = featurestore_v1_feature_view_query_service_pb2_grpc.FeatureViewQueryServiceStub(channel)
    reply = await source.PeekFeatureView(
        featurestore_v1_feature_view_query_service_pb2.PeekFeatureViewRequest(feature_view_id="current-push-feature-view-message"),
        timeout=5,
    )
    record = PushFeatureViewMessageRecord(
        message=reply.result.message,
        correlation_id=normalize(reply.result.correlation_id),
    )
    await act_on_push_feature_view_message(channel, "patient-home", record)


async def act_on_push_feature_view_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: PushFeatureViewMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "dispatch-order": lambda: PushFeatureViewMessageDispatchOrder(channel).send(record),
        "patient-home": lambda: PushFeatureViewMessagePatientHome(channel).send(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
