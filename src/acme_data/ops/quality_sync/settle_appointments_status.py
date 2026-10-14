"""Settle appointments status: reads acme.appointments.v1.AppointmentQueryService/SummarizeAppointments and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.appointments.v1 import appointment_query_service_pb2 as appointments_v1_appointment_query_service_pb2
from acme.appointments.v1 import (
    appointment_query_service_pb2_grpc as appointments_v1_appointment_query_service_pb2_grpc,
)
from acme.metrics.v1 import metric_series_admin_service_pb2 as metrics_v1_metric_series_admin_service_pb2
from acme.metrics.v1 import metric_series_admin_service_pb2_grpc as metrics_v1_metric_series_admin_service_pb2_grpc
from acme.recruiting.v1 import job_opening_service_pb2 as recruiting_v1_job_opening_service_pb2
from acme.recruiting.v1 import job_opening_service_pb2_grpc as recruiting_v1_job_opening_service_pb2_grpc
from acme.recruiting.v1 import recruiting_pb2 as recruiting_v1_recruiting_pb2
from acme.seating.v1 import seat_map_service_pb2 as seating_v1_seat_map_service_pb2
from acme.seating.v1 import seat_map_service_pb2_grpc as seating_v1_seat_map_service_pb2_grpc

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettleAppointmentsStatusRecord:
    """What settle_appointments_status keeps of each SummarizeAppointments response."""

    status: str
    download_uri: str


class SettleAppointmentsStatusTarget(Protocol):
    """Where settle_appointments_status hands each record."""

    async def write(self, record: SettleAppointmentsStatusRecord) -> None: ...


class SettleAppointmentsStatusSeatMap:
    """Hands records to acme.seating.v1.SeatMapService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = seating_v1_seat_map_service_pb2_grpc.SeatMapServiceStub(channel)

    async def write(self, record: SettleAppointmentsStatusRecord) -> None:
        await self.stub.DeleteSeatMap(
            seating_v1_seat_map_service_pb2.DeleteSeatMapRequest(
                seat_map_id=record.status,
                etag=record.download_uri,
            ),
            timeout=30,
        )


class SettleAppointmentsStatusMetricSeriesAdmin:
    """Hands records to acme.metrics.v1.MetricSeriesAdminService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_series_admin_service_pb2_grpc.MetricSeriesAdminServiceStub(channel)

    @retry_transient
    async def write(self, record: SettleAppointmentsStatusRecord) -> None:
        await self.stub.UnlockMetricSeries(
            metrics_v1_metric_series_admin_service_pb2.UnlockMetricSeriesRequest(
                metric_series_id=record.download_uri,
            ),
            timeout=30,
        )


class SettleAppointmentsStatusJobOpening:
    """Sends records to acme.recruiting.v1.JobOpeningService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = recruiting_v1_job_opening_service_pb2_grpc.JobOpeningServiceStub(channel)

    async def write(self, record: SettleAppointmentsStatusRecord) -> None:
        await self.stub.UpdateJobOpening(
            recruiting_v1_job_opening_service_pb2.UpdateJobOpeningRequest(
                job_opening=recruiting_v1_recruiting_pb2.JobOpening(number=record.status),
            ),
            timeout=30,
        )


async def settle_appointments_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.appointments.v1.AppointmentQueryService/SummarizeAppointments and hands what it keeps to the sink
    of its kind.
    """
    source = appointments_v1_appointment_query_service_pb2_grpc.AppointmentQueryServiceStub(channel)
    got = await source.SummarizeAppointments(
        appointments_v1_appointment_query_service_pb2.SummarizeAppointmentsRequest(appointment_id="default-settle-appointments-status"),
        timeout=30,
    )
    entry = SettleAppointmentsStatusRecord(
        status=got.result.status,
        download_uri=got.download_uri,
    )
    sinks: dict[str, SettleAppointmentsStatusTarget] = {
        "seat-map": SettleAppointmentsStatusSeatMap(channel),
        "metric-series-admin": SettleAppointmentsStatusMetricSeriesAdmin(channel),
        "job-opening": SettleAppointmentsStatusJobOpening(channel),
    }
    sink = sinks.get(os.environ.get("SETTLE_APPOINTMENTS_STATUS_TARGET", ""))
    if sink is None:
        return
    await sink.write(entry)
