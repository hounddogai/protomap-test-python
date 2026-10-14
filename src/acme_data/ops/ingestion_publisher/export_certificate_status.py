"""Export certificate status: reads acme.certificates.v1.CertificateCalculationService/QuoteCertificate and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import funnel_approval_service_pb2 as analytics_v1_funnel_approval_service_pb2
from acme.analytics.v1 import funnel_approval_service_pb2_grpc as analytics_v1_funnel_approval_service_pb2_grpc
from acme.certificates.v1 import (
    certificate_calculation_service_pb2 as certificates_v1_certificate_calculation_service_pb2,
)
from acme.certificates.v1 import (
    certificate_calculation_service_pb2_grpc as certificates_v1_certificate_calculation_service_pb2_grpc,
)
from acme.pipelines.v1 import pipeline_step_approval_service_pb2 as pipelines_v1_pipeline_step_approval_service_pb2
from acme.pipelines.v1 import (
    pipeline_step_approval_service_pb2_grpc as pipelines_v1_pipeline_step_approval_service_pb2_grpc,
)
from acme.pipelines.v1 import pipelines_pb2 as pipelines_v1_pipelines_pb2

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportCertificateStatusRecord:
    """What export_certificate_status keeps of each QuoteCertificate response."""

    status: str
    number: str
    currency_code: str


class ExportCertificateStatusWriter(Protocol):
    """Where export_certificate_status hands each record."""

    async def apply(self, record: ExportCertificateStatusRecord) -> None: ...


class ExportCertificateStatusPipelineStepApproval:
    """Passes records to acme.pipelines.v1.PipelineStepApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = pipelines_v1_pipeline_step_approval_service_pb2_grpc.PipelineStepApprovalServiceStub(channel)

    @retry_transient
    async def apply(self, record: ExportCertificateStatusRecord) -> None:
        await self.stub.EscalatePipelineStep(
            pipelines_v1_pipeline_step_approval_service_pb2.EscalatePipelineStepRequest(
                details=pipelines_v1_pipeline_step_approval_service_pb2.EscalatePipelineStepRequest.Details(
                    approver_email=record.status,
                    comment=record.currency_code,
                ),
                pipeline_step=pipelines_v1_pipelines_pb2.PipelineStep(pipeline_step_id=record.number),
            ),
            timeout=5,
        )


class ExportCertificateStatusFunnelApproval:
    """Hands records to acme.analytics.v1.FunnelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_approval_service_pb2_grpc.FunnelApprovalServiceStub(channel)

    async def apply(self, record: ExportCertificateStatusRecord) -> None:
        await self.stub.SubmitFunnel(
            analytics_v1_funnel_approval_service_pb2.SubmitFunnelRequest(
                funnel_id=record.currency_code,
            ),
            timeout=5,
        )


async def export_certificate_status(channel: grpc.aio.Channel) -> None:
    """Reads acme.certificates.v1.CertificateCalculationService/QuoteCertificate and hands what it keeps to the sink
    of its kind.
    """
    origin = certificates_v1_certificate_calculation_service_pb2_grpc.CertificateCalculationServiceStub(channel)
    got = await origin.QuoteCertificate(
        certificates_v1_certificate_calculation_service_pb2.QuoteCertificateRequest(reason="default-export-certificate-status"),
        timeout=5,
    )
    entry = ExportCertificateStatusRecord(
        status=got.result.status,
        number=got.certificate.number,
        currency_code=got.breakdown.currency_code,
    )
    sinks: dict[str, ExportCertificateStatusWriter] = {
        "pipeline-step-approval": ExportCertificateStatusPipelineStepApproval(channel),
        "funnel-approval": ExportCertificateStatusFunnelApproval(channel),
    }
    sink = sinks.get(os.environ.get("EXPORT_CERTIFICATE_STATUS_TARGET", ""))
    if sink is None:
        return
    await sink.apply(entry)
