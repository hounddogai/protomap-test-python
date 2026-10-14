"""Hand off dashboard export message: reads acme.metrics.v1.DashboardExportService/ShareDashboardExport and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.labeling.v1 import label_set_validation_service_pb2 as labeling_v1_label_set_validation_service_pb2
from acme.labeling.v1 import label_set_validation_service_pb2_grpc as labeling_v1_label_set_validation_service_pb2_grpc
from acme.labeling.v1 import labeling_pb2 as labeling_v1_labeling_pb2
from acme.metrics.v1 import dashboard_export_service_pb2 as metrics_v1_dashboard_export_service_pb2
from acme.metrics.v1 import dashboard_export_service_pb2_grpc as metrics_v1_dashboard_export_service_pb2_grpc
from acme.tours.v1 import tour_query_service_pb2 as tours_v1_tour_query_service_pb2
from acme.tours.v1 import tour_query_service_pb2_grpc as tours_v1_tour_query_service_pb2_grpc

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class HandOffDashboardExportMessageRecord:
    """What hand_off_dashboard_export_message keeps of each ShareDashboardExport response."""

    message: str
    correlation_id: str
    number: str
    status: str


class HandOffDashboardExportMessageDestination(Protocol):
    """Where hand_off_dashboard_export_message hands each record."""

    async def apply(self, record: HandOffDashboardExportMessageRecord) -> None: ...


class HandOffDashboardExportMessageTourQuery:
    """Hands records to acme.tours.v1.TourQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = tours_v1_tour_query_service_pb2_grpc.TourQueryServiceStub(channel)

    async def apply(self, record: HandOffDashboardExportMessageRecord) -> None:
        await self.stub.LookupTour(tours_v1_tour_query_service_pb2.LookupTourRequest(tour_id=record.status), timeout=5)


class HandOffDashboardExportMessageLabelSetValidation:
    """Hands records to acme.labeling.v1.LabelSetValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = labeling_v1_label_set_validation_service_pb2_grpc.LabelSetValidationServiceStub(channel)

    async def apply(self, record: HandOffDashboardExportMessageRecord) -> None:
        await self.stub.CheckLabelSetEligibility(
            labeling_v1_label_set_validation_service_pb2.CheckLabelSetEligibilityRequest(
                label_set_id=record.number,
                label_set=labeling_v1_labeling_pb2.LabelSet(name=record.correlation_id),
            ),
            timeout=5,
        )


async def hand_off_dashboard_export_message(channel: grpc.aio.Channel) -> None:
    """Reads acme.metrics.v1.DashboardExportService/ShareDashboardExport and hands what it keeps to the sink of its
    kind.
    """
    source = metrics_v1_dashboard_export_service_pb2_grpc.DashboardExportServiceStub(channel)
    response = await source.ShareDashboardExport(
        metrics_v1_dashboard_export_service_pb2.ShareDashboardExportRequest(dashboard_id="current-hand-off-dashboard-export-message"),
        timeout=5,
    )
    row = HandOffDashboardExportMessageRecord(
        message=response.result.message,
        correlation_id=response.result.correlation_id,
        number=normalize(response.dashboard.number),
        status=response.outcome.status,
    )
    await act_on_hand_off_dashboard_export_message(channel, "tour-query", row)


async def act_on_hand_off_dashboard_export_message(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffDashboardExportMessageRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "tour-query": lambda: HandOffDashboardExportMessageTourQuery(channel).apply(record),
        "label-set-validation": lambda: HandOffDashboardExportMessageLabelSetValidation(channel).apply(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
