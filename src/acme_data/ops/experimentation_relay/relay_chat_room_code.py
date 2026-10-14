"""Relay chat room code: reads acme.chat.v1.ChatRoomService/GetChatRoom and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.chat.v1 import chat_room_service_pb2 as chat_v1_chat_room_service_pb2
from acme.chat.v1 import chat_room_service_pb2_grpc as chat_v1_chat_room_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_reporting_service_pb2 as pipelines_v1_pipeline_step_reporting_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_reporting_service_pb2_grpc as pipelines_v1_pipeline_step_reporting_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_validation_service_pb2 as pipelines_v1_pipeline_step_validation_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_validation_service_pb2_grpc as pipelines_v1_pipeline_step_validation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RelayChatRoomCodeRecord:
    """What relay_chat_room_code keeps of each GetChatRoom response."""

    code: str
    name: str


class RelayChatRoomCodeSink(Protocol):
    """Where relay_chat_room_code hands each record."""

    async def send(self, record: RelayChatRoomCodeRecord) -> None: ...


class RelayChatRoomCodePipelineStepReporting:
    """Hands records to acme.pipelines.v1.PipelineStepReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_reporting_service_pb2_grpc.PipelineStepReportingServiceStub(channel)

    async def send(self, record: RelayChatRoomCodeRecord) -> None:
        await self.stub.GeneratePipelineStepReport(
            pipelines_v1_pipeline_step_reporting_service_pb2.GeneratePipelineStepReportRequest(
                details=pipelines_v1_pipeline_step_reporting_service_pb2.GeneratePipelineStepReportRequest.Details(
                    format=record.name,
                ),
                pipeline_step_id=record.code,
            ),
            timeout=30,
        )


class RelayChatRoomCodePipelineStepValidation:
    """Hands records to acme.pipelines.v1.PipelineStepValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_validation_service_pb2_grpc.PipelineStepValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: RelayChatRoomCodeRecord) -> None:
        await self.stub.ScorePipelineStep(
            pipelines_v1_pipeline_step_validation_service_pb2.ScorePipelineStepRequest(
                pipeline_step=pipelines_v1_pipelines_pb2.PipelineStep(pipeline_step_id=record.code),
            ),
            timeout=30,
        )


class RelayChatRoomCodeLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def send(self, record: RelayChatRoomCodeRecord) -> None:
        log.info("no sink for record %s", record.code)


async def relay_chat_room_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.chat.v1.ChatRoomService/GetChatRoom and hands what it keeps to the sink of its kind."""
    upstream = chat_v1_chat_room_service_pb2_grpc.ChatRoomServiceStub(channel)
    reply = await upstream.GetChatRoom(
        chat_v1_chat_room_service_pb2.GetChatRoomRequest(chat_room_id="nightly-relay-chat-room-code"),
        timeout=30,
    )
    entry = RelayChatRoomCodeRecord(
        code=reply.chat_room.code,
        name=normalize(reply.chat_room.name),
    )
    await dispatch_relay_chat_room_code(channel, "pipeline-step-validation", entry)


async def dispatch_relay_chat_room_code(channel: grpc.aio.Channel, kind: str, record: RelayChatRoomCodeRecord) -> None:
    """Picks the writer of a kind and runs it."""
    write = RelayChatRoomCodeLogOnly().send
    if kind == "pipeline-step-reporting":
        write = RelayChatRoomCodePipelineStepReporting(channel).send
    elif kind == "pipeline-step-validation":
        write = RelayChatRoomCodePipelineStepValidation(channel).send
    await write(record)
