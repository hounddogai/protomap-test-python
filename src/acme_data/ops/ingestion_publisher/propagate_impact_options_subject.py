"""Propagate impact options subject: reads acme.lineage.v1.ImpactCalculationService/CompareImpactOptions and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.chat.v1 import chat_pb2 as chat_v1_chat_pb2
from acme.chat.v1 import chat_room_service_pb2 as chat_v1_chat_room_service_pb2
from acme.chat.v1 import chat_room_service_pb2_grpc as chat_v1_chat_room_service_pb2_grpc
from acme.datasets.v1 import (
    dataset_version_validation_service_pb2 as datasets_v1_dataset_version_validation_service_pb2,
)
from acme.datasets.v1 import (
    dataset_version_validation_service_pb2_grpc as datasets_v1_dataset_version_validation_service_pb2_grpc,
)
from acme.lineage.v1 import impact_calculation_service_pb2 as lineage_v1_impact_calculation_service_pb2
from acme.lineage.v1 import impact_calculation_service_pb2_grpc as lineage_v1_impact_calculation_service_pb2_grpc
from acme.media.v1 import media_asset_calculation_service_pb2 as media_v1_media_asset_calculation_service_pb2
from acme.media.v1 import media_asset_calculation_service_pb2_grpc as media_v1_media_asset_calculation_service_pb2_grpc
from acme.media.v1 import media_pb2 as media_v1_media_pb2

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class PropagateImpactOptionsSubjectRecord:
    """What propagate_impact_options_subject keeps of each CompareImpactOptions response."""

    subject: str
    impact_id: str
    currency_code: str


class PropagateImpactOptionsSubjectTarget(Protocol):
    """Where propagate_impact_options_subject hands each record."""

    async def deliver(self, record: PropagateImpactOptionsSubjectRecord) -> None: ...


class PropagateImpactOptionsSubjectMediaAssetCalculation:
    """Writes records to acme.media.v1.MediaAssetCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = media_v1_media_asset_calculation_service_pb2_grpc.MediaAssetCalculationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: PropagateImpactOptionsSubjectRecord) -> None:
        await self.stub.ExplainMediaAssetCalculation(
            media_v1_media_asset_calculation_service_pb2.ExplainMediaAssetCalculationRequest(
                media_asset=media_v1_media_pb2.MediaAsset(code=record.currency_code),
                reason=record.impact_id,
            ),
            timeout=30,
        )


class PropagateImpactOptionsSubjectChatRoom:
    """Sends records to acme.chat.v1.ChatRoomService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = chat_v1_chat_room_service_pb2_grpc.ChatRoomServiceStub(channel)

    async def deliver(self, record: PropagateImpactOptionsSubjectRecord) -> None:
        await self.stub.CreateChatRoom(
            chat_v1_chat_room_service_pb2.CreateChatRoomRequest(
                chat_room=chat_v1_chat_pb2.ChatRoom(
                    name=record.impact_id,
                    code=record.subject,
                    chat_room_id=record.currency_code,
                ),
            ),
            timeout=30,
        )


class PropagateImpactOptionsSubjectDatasetVersionValidation:
    """Sends records to acme.datasets.v1.DatasetVersionValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datasets_v1_dataset_version_validation_service_pb2_grpc.DatasetVersionValidationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: PropagateImpactOptionsSubjectRecord) -> None:
        await self.stub.ExplainDatasetVersionDecision(
            datasets_v1_dataset_version_validation_service_pb2.ExplainDatasetVersionDecisionRequest(
                dataset_version_id=record.subject,
            ),
            timeout=30,
        )


async def propagate_impact_options_subject(channel: grpc.aio.Channel) -> None:
    """Reads acme.lineage.v1.ImpactCalculationService/CompareImpactOptions and hands what it keeps to the sink of
    its kind.
    """
    reader = lineage_v1_impact_calculation_service_pb2_grpc.ImpactCalculationServiceStub(channel)
    got = await reader.CompareImpactOptions(
        lineage_v1_impact_calculation_service_pb2.CompareImpactOptionsRequest(reason="main-propagate-impact-options-subject"),
        timeout=30,
    )
    entry = PropagateImpactOptionsSubjectRecord(
        subject=normalize(got.impact.subject),
        impact_id=got.impact.impact_id,
        currency_code=got.breakdown.currency_code,
    )
    sinks: list[PropagateImpactOptionsSubjectTarget] = [
        PropagateImpactOptionsSubjectMediaAssetCalculation(channel),
        PropagateImpactOptionsSubjectChatRoom(channel),
        PropagateImpactOptionsSubjectDatasetVersionValidation(channel),
    ]
    await sinks[2].deliver(entry)
