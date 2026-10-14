"""Sync entity report status: reads acme.featurestore.v1.EntityReportingService/ShareEntityReport and hands what it
keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.anomalies.v1 import anomalies_pb2 as anomalies_v1_anomalies_pb2
from acme.anomalies.v1 import (
    anomaly_feedback_calculation_service_pb2 as anomalies_v1_anomaly_feedback_calculation_service_pb2,
)
from acme.anomalies.v1 import (
    anomaly_feedback_calculation_service_pb2_grpc as anomalies_v1_anomaly_feedback_calculation_service_pb2_grpc,
)
from acme.featurestore.v1 import entity_reporting_service_pb2 as featurestore_v1_entity_reporting_service_pb2
from acme.featurestore.v1 import entity_reporting_service_pb2_grpc as featurestore_v1_entity_reporting_service_pb2_grpc
from acme.forecasting.v1 import scenario_calculation_service_pb2 as forecasting_v1_scenario_calculation_service_pb2
from acme.forecasting.v1 import (
    scenario_calculation_service_pb2_grpc as forecasting_v1_scenario_calculation_service_pb2_grpc,
)
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2 as prescriptions_v1_prescription_calculation_service_pb2,
)
from acme.prescriptions.v1 import (
    prescription_calculation_service_pb2_grpc as prescriptions_v1_prescription_calculation_service_pb2_grpc,
)
from acme.prescriptions.v1 import prescriptions_pb2 as prescriptions_v1_prescriptions_pb2

from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncEntityReportStatusRecord:
    """What sync_entity_report_status keeps of each ShareEntityReport response."""

    status: str
    reference_id: str
    entity_id: str


class SyncEntityReportStatusSink(Protocol):
    """Where sync_entity_report_status hands each record."""

    async def write(self, record: SyncEntityReportStatusRecord) -> None: ...


class SyncEntityReportStatusAnomalyFeedbackCalculation:
    """Passes records to acme.anomalies.v1.AnomalyFeedbackCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = anomalies_v1_anomaly_feedback_calculation_service_pb2_grpc.AnomalyFeedbackCalculationServiceStub(
            channel,
        )

    async def write(self, record: SyncEntityReportStatusRecord) -> None:
        await self.stub.SimulateAnomalyFeedback(
            anomalies_v1_anomaly_feedback_calculation_service_pb2.SimulateAnomalyFeedbackRequest(
                anomaly_feedback=anomalies_v1_anomalies_pb2.AnomalyFeedback(correlation_id=record.reference_id),
                reason=record.entity_id,
            ),
            timeout=10,
        )


class SyncEntityReportStatusPrescriptionCalculation:
    """Writes records to acme.prescriptions.v1.PrescriptionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = prescriptions_v1_prescription_calculation_service_pb2_grpc.PrescriptionCalculationServiceStub(
            channel,
        )

    @retry_transient
    async def write(self, record: SyncEntityReportStatusRecord) -> None:
        await self.stub.QuotePrescription(
            prescriptions_v1_prescription_calculation_service_pb2.QuotePrescriptionRequest(
                prescription_id=record.status,
                prescription=prescriptions_v1_prescriptions_pb2.Prescription(
                    prescription_id=record.entity_id,
                    notes=record.reference_id,
                ),
            ),
            timeout=10,
        )


class SyncEntityReportStatusScenarioCalculation:
    """Hands records to acme.forecasting.v1.ScenarioCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_scenario_calculation_service_pb2_grpc.ScenarioCalculationServiceStub(channel)

    async def write(self, record: SyncEntityReportStatusRecord) -> None:
        await self.stub.CalculateScenario(
            forecasting_v1_scenario_calculation_service_pb2.CalculateScenarioRequest(
                scenario_id=record.entity_id,
                reason=record.reference_id,
            ),
            timeout=10,
        )


class SyncEntityReportStatusLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def write(self, record: SyncEntityReportStatusRecord) -> None:
        log.info("no sink for record %s", record.status)


async def sync_entity_report_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.EntityReportingService/ShareEntityReport and hands what it keeps to the sink of
    its kind.
    """
    source = featurestore_v1_entity_reporting_service_pb2_grpc.EntityReportingServiceStub(channel)
    reply = await source.ShareEntityReport(
        featurestore_v1_entity_reporting_service_pb2.ShareEntityReportRequest(entity_id="main-sync-entity-report-status"),
        timeout=10,
    )
    record = SyncEntityReportStatusRecord(
        status=reply.outcome.status,
        reference_id=reply.outcome.reference_id,
        entity_id=reply.entity.entity_id,
    )
    await dispatch_sync_entity_report_status(channel, "scenario-calculation", record)


async def dispatch_sync_entity_report_status(
    channel: grpc.aio.Channel,
    kind: str,
    record: SyncEntityReportStatusRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = SyncEntityReportStatusLogOnly().write
    if kind == "anomaly-feedback-calculation":
        write = SyncEntityReportStatusAnomalyFeedbackCalculation(channel).write
    elif kind == "prescription-calculation":
        write = SyncEntityReportStatusPrescriptionCalculation(channel).write
    elif kind == "scenario-calculation":
        write = SyncEntityReportStatusScenarioCalculation(channel).write
    await write(record)
