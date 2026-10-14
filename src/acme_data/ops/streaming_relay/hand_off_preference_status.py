"""Hand off preference status: reads acme.customers.v1.PreferenceLifecycleService/ExpirePreference and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import detector_query_service_pb2 as anomalies_v1_detector_query_service_pb2
from acme.anomalies.v1 import detector_query_service_pb2_grpc as anomalies_v1_detector_query_service_pb2_grpc
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.customers.v1 import preference_lifecycle_service_pb2 as customers_v1_preference_lifecycle_service_pb2
from acme.customers.v1 import (
    preference_lifecycle_service_pb2_grpc as customers_v1_preference_lifecycle_service_pb2_grpc,
)
from acme.featurestore.v1 import (
    feature_view_validation_service_pb2 as featurestore_v1_feature_view_validation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_view_validation_service_pb2_grpc as featurestore_v1_feature_view_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffPreferenceStatusRecord:
    """What hand_off_preference_status keeps of each ExpirePreference response."""

    status: str
    reference_id: str
    name: str


class HandOffPreferenceStatusWriter(Protocol):
    """Where hand_off_preference_status hands each record."""

    async def send(self, record: HandOffPreferenceStatusRecord) -> None: ...


class HandOffPreferenceStatusFeatureViewValidation:
    """Hands records to acme.featurestore.v1.FeatureViewValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_view_validation_service_pb2_grpc.FeatureViewValidationServiceStub(channel)

    @retry_transient
    async def send(self, record: HandOffPreferenceStatusRecord) -> None:
        await self.stub.ExplainFeatureViewDecision(
            featurestore_v1_feature_view_validation_service_pb2.ExplainFeatureViewDecisionRequest(
                feature_view_id=record.status,
            ),
            timeout=10,
        )


class HandOffPreferenceStatusDetectorQuery:
    """Sends records to acme.anomalies.v1.DetectorQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_query_service_pb2_grpc.DetectorQueryServiceStub(channel)

    async def send(self, record: HandOffPreferenceStatusRecord) -> None:
        await self.stub.BrowseDetectors(
            anomalies_v1_detector_query_service_pb2.BrowseDetectorsRequest(
                filter=anomalies_v1_detector_query_service_pb2.BrowseDetectorsRequest.Filter(region=record.status),
                page=common_v1_paging_pb2.PageRequest(page_token=record.reference_id),
            ),
            timeout=10,
        )


async def hand_off_preference_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.PreferenceLifecycleService/ExpirePreference and hands what it keeps to the sink of
    its kind.
    """
    source = customers_v1_preference_lifecycle_service_pb2_grpc.PreferenceLifecycleServiceStub(channel)
    found = await source.ExpirePreference(
        customers_v1_preference_lifecycle_service_pb2.ExpirePreferenceRequest(reason="primary-hand-off-preference-status"),
        timeout=10,
    )
    record = HandOffPreferenceStatusRecord(
        status=found.result.status,
        reference_id=normalize(found.outcome.reference_id),
        name=normalize(found.preference.name),
    )
    sinks: list[HandOffPreferenceStatusWriter] = [
        HandOffPreferenceStatusFeatureViewValidation(channel),
        HandOffPreferenceStatusDetectorQuery(channel),
    ]
    await sinks[1].send(record)
