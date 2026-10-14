"""Settle deployment status: reads acme.modelregistry.v1.DeploymentApprovalService/RejectDeployment and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import data_share_reporting_service_pb2 as datahub_v1_data_share_reporting_service_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2_grpc as datahub_v1_data_share_reporting_service_pb2_grpc
from acme.drivers.v1 import driver_calculation_service_pb2 as drivers_v1_driver_calculation_service_pb2
from acme.drivers.v1 import driver_calculation_service_pb2_grpc as drivers_v1_driver_calculation_service_pb2_grpc
from acme.modelregistry.v1 import deployment_approval_service_pb2 as modelregistry_v1_deployment_approval_service_pb2
from acme.modelregistry.v1 import (
    deployment_approval_service_pb2_grpc as modelregistry_v1_deployment_approval_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2 as modelregistry_v1_deployment_validation_service_pb2,
)
from acme.modelregistry.v1 import (
    deployment_validation_service_pb2_grpc as modelregistry_v1_deployment_validation_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class SettleDeploymentStatusRecord:
    """What settle_deployment_status keeps of each RejectDeployment response."""

    status: str
    result_status: str


class SettleDeploymentStatusTarget(Protocol):
    """Where settle_deployment_status hands each record."""

    async def write(self, record: SettleDeploymentStatusRecord) -> None: ...


class SettleDeploymentStatusDriverCalculation:
    """Sends records to acme.drivers.v1.DriverCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = drivers_v1_driver_calculation_service_pb2_grpc.DriverCalculationServiceStub(channel)

    @retry_transient
    async def write(self, record: SettleDeploymentStatusRecord) -> None:
        await self.stub.GetDriverRates(
            drivers_v1_driver_calculation_service_pb2.GetDriverRatesRequest(
                driver_id=record.result_status,
            ),
            timeout=5,
        )


class SettleDeploymentStatusDeploymentValidation:
    """Writes records to acme.modelregistry.v1.DeploymentValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_deployment_validation_service_pb2_grpc.DeploymentValidationServiceStub(channel)

    @retry_transient
    async def write(self, record: SettleDeploymentStatusRecord) -> None:
        await self.stub.ScoreDeployment(
            modelregistry_v1_deployment_validation_service_pb2.ScoreDeploymentRequest(
                details=modelregistry_v1_deployment_validation_service_pb2.ScoreDeploymentRequest.Details(
                    currency_code=record.result_status,
                ),
                deployment_id=record.status,
            ),
            timeout=5,
        )


class SettleDeploymentStatusDataShareReporting:
    """Hands records to acme.datahub.v1.DataShareReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_reporting_service_pb2_grpc.DataShareReportingServiceStub(channel)

    @retry_transient
    async def write(self, record: SettleDeploymentStatusRecord) -> None:
        await self.stub.GenerateDataShareReport(
            datahub_v1_data_share_reporting_service_pb2.GenerateDataShareReportRequest(
                details=datahub_v1_data_share_reporting_service_pb2.GenerateDataShareReportRequest.Details(
                    format=record.status,
                    cron=record.result_status,
                ),
            ),
            timeout=5,
        )


async def settle_deployment_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.modelregistry.v1.DeploymentApprovalService/RejectDeployment and hands what it keeps to the sink of
    its kind.
    """
    upstream = modelregistry_v1_deployment_approval_service_pb2_grpc.DeploymentApprovalServiceStub(channel)
    got = await upstream.RejectDeployment(
        modelregistry_v1_deployment_approval_service_pb2.RejectDeploymentRequest(reason="current-settle-deployment-status"),
        timeout=5,
    )
    entry = SettleDeploymentStatusRecord(
        status=normalize(got.outcome.status),
        result_status=normalize(got.result.status),
    )
    sinks: dict[str, SettleDeploymentStatusTarget] = {
        "driver-calculation": SettleDeploymentStatusDriverCalculation(channel),
        "deployment-validation": SettleDeploymentStatusDeploymentValidation(channel),
        "data-share-reporting": SettleDeploymentStatusDataShareReporting(channel),
    }
    for kind, sink in sinks.items():
        if kind != "driver-calculation":
            continue
        await sink.write(entry)
