"""Route pipeline step export id: reads acme.pipelines.v1.PipelineStepExportService/SchedulePipelineStepExport and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import detector_workflow_service_pb2 as anomalies_v1_detector_workflow_service_pb2
from acme.anomalies.v1 import detector_workflow_service_pb2_grpc as anomalies_v1_detector_workflow_service_pb2_grpc
from acme.customers.v1 import household_calculation_service_pb2 as customers_v1_household_calculation_service_pb2
from acme.customers.v1 import (
    household_calculation_service_pb2_grpc as customers_v1_household_calculation_service_pb2_grpc,
)
from acme.fleet.v1 import fleet_pb2 as fleet_v1_fleet_pb2
from acme.fleet.v1 import vehicle_service_pb2 as fleet_v1_vehicle_service_pb2
from acme.fleet.v1 import vehicle_service_pb2_grpc as fleet_v1_vehicle_service_pb2_grpc
from acme.pipelines.v1 import pipeline_step_export_service_pb2 as pipelines_v1_pipeline_step_export_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_export_service_pb2_grpc as pipelines_v1_pipeline_step_export_service_pb2_grpc,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RoutePipelineStepExportIdRecord:
    """What route_pipeline_step_export_id keeps of each SchedulePipelineStepExport response."""

    report_id: str
    timezone: str


class RoutePipelineStepExportIdSink(Protocol):
    """Where route_pipeline_step_export_id hands each record."""

    async def write(self, record: RoutePipelineStepExportIdRecord) -> None: ...


class RoutePipelineStepExportIdVehicle:
    """Writes records to acme.fleet.v1.VehicleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = fleet_v1_vehicle_service_pb2_grpc.VehicleServiceStub(channel)

    async def write(self, record: RoutePipelineStepExportIdRecord) -> None:
        await self.stub.CreateVehicle(
            fleet_v1_vehicle_service_pb2.CreateVehicleRequest(
                vehicle=fleet_v1_fleet_pb2.Vehicle(vehicle_id=record.timezone),
            ),
            timeout=10,
        )


class RoutePipelineStepExportIdDetectorWorkflow:
    """Passes records to acme.anomalies.v1.DetectorWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_detector_workflow_service_pb2_grpc.DetectorWorkflowServiceStub(channel)

    async def write(self, record: RoutePipelineStepExportIdRecord) -> None:
        await self.stub.RetryDetectorWorkflow(
            anomalies_v1_detector_workflow_service_pb2.RetryDetectorWorkflowRequest(
                detector=anomalies_v1_anomalies_pb2.Detector(name=record.report_id),
            ),
            timeout=10,
        )


class RoutePipelineStepExportIdHouseholdCalculation:
    """Passes records to acme.customers.v1.HouseholdCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_household_calculation_service_pb2_grpc.HouseholdCalculationServiceStub(channel)

    async def write(self, record: RoutePipelineStepExportIdRecord) -> None:
        await self.stub.QuoteHousehold(
            customers_v1_household_calculation_service_pb2.QuoteHouseholdRequest(
                reason=record.timezone,
            ),
            timeout=10,
        )


class RoutePipelineStepExportIdLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: RoutePipelineStepExportIdRecord) -> None:
        log.info("no sink for record %s", record.report_id)


async def route_pipeline_step_export_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.pipelines.v1.PipelineStepExportService/SchedulePipelineStepExport and hands what it keeps to the
    sink of its kind.
    """
    reader = pipelines_v1_pipeline_step_export_service_pb2_grpc.PipelineStepExportServiceStub(channel)
    reply = await reader.SchedulePipelineStepExport(
        pipelines_v1_pipeline_step_export_service_pb2.SchedulePipelineStepExportRequest(pipeline_step_id="default-route-pipeline-step-export-id"),
        timeout=10,
    )
    row = RoutePipelineStepExportIdRecord(
        report_id=reply.report_id,
        timezone=reply.period.timezone,
    )
    await deliver_route_pipeline_step_export_id(channel, "household-calculation", row)


async def deliver_route_pipeline_step_export_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: RoutePipelineStepExportIdRecord,
) -> None:
    """Hands a record to the sink of its kind."""
    sink: RoutePipelineStepExportIdSink = RoutePipelineStepExportIdLogOnly()
    if kind == "vehicle":
        sink = RoutePipelineStepExportIdVehicle(channel)
    elif kind == "detector-workflow":
        sink = RoutePipelineStepExportIdDetectorWorkflow(channel)
    elif kind == "household-calculation":
        sink = RoutePipelineStepExportIdHouseholdCalculation(channel)
    await sink.write(record)
