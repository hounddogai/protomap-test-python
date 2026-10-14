"""Mirror patient homes token: reads acme.patientapp.v1.PatientHomeQueryService/SuggestPatientHomes and hands what
it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.datahub.v1 import workspace_approval_service_pb2 as datahub_v1_workspace_approval_service_pb2
from acme.datahub.v1 import workspace_approval_service_pb2_grpc as datahub_v1_workspace_approval_service_pb2_grpc
from acme.featurestore.v1 import (
    feature_value_reporting_service_pb2 as featurestore_v1_feature_value_reporting_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_reporting_service_pb2_grpc as featurestore_v1_feature_value_reporting_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2 as modelregistry_v1_model_version_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2_grpc as modelregistry_v1_model_version_workflow_service_pb2_grpc,
)
from acme.patientapp.v1 import patient_home_query_service_pb2 as patientapp_v1_patient_home_query_service_pb2
from acme.patientapp.v1 import patient_home_query_service_pb2_grpc as patientapp_v1_patient_home_query_service_pb2_grpc

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class MirrorPatientHomesTokenRecord:
    """What mirror_patient_homes_token keeps of each SuggestPatientHomes response."""

    next_page_token: str
    correlation_id: str


class MirrorPatientHomesTokenTarget(Protocol):
    """Where mirror_patient_homes_token hands each record."""

    async def forward(self, record: MirrorPatientHomesTokenRecord) -> None: ...


class MirrorPatientHomesTokenWorkspaceApproval:
    """Hands records to acme.datahub.v1.WorkspaceApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_approval_service_pb2_grpc.WorkspaceApprovalServiceStub(channel)

    async def forward(self, record: MirrorPatientHomesTokenRecord) -> None:
        await self.stub.SubmitWorkspace(
            datahub_v1_workspace_approval_service_pb2.SubmitWorkspaceRequest(
                workspace=datahub_v1_datahub_pb2.Workspace(subject=record.next_page_token),
                details=datahub_v1_workspace_approval_service_pb2.SubmitWorkspaceRequest.Details(
                    approver_email=record.correlation_id,
                ),
            ),
            timeout=10,
        )


class MirrorPatientHomesTokenModelVersionWorkflow:
    """Passes records to acme.modelregistry.v1.ModelVersionWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_workflow_service_pb2_grpc.ModelVersionWorkflowServiceStub(channel)

    @retry_transient
    async def forward(self, record: MirrorPatientHomesTokenRecord) -> None:
        await self.stub.ListModelVersionWorkflows(
            modelregistry_v1_model_version_workflow_service_pb2.ListModelVersionWorkflowsRequest(
                filter=modelregistry_v1_model_version_workflow_service_pb2.ListModelVersionWorkflowsRequest.Filter(
                    owner_id=record.next_page_token,
                ),
            ),
            timeout=10,
        )


class MirrorPatientHomesTokenFeatureValueReporting:
    """Writes records to acme.featurestore.v1.FeatureValueReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = featurestore_v1_feature_value_reporting_service_pb2_grpc.FeatureValueReportingServiceStub(channel)

    async def forward(self, record: MirrorPatientHomesTokenRecord) -> None:
        await self.stub.ShareFeatureValueReport(
            featurestore_v1_feature_value_reporting_service_pb2.ShareFeatureValueReportRequest(
                reason=record.next_page_token,
            ),
            timeout=10,
        )


async def mirror_patient_homes_token(channel: grpc.aio.Channel) -> None:
    """Reads acme.patientapp.v1.PatientHomeQueryService/SuggestPatientHomes and hands what it keeps to the sink of
    its kind.
    """
    source = patientapp_v1_patient_home_query_service_pb2_grpc.PatientHomeQueryServiceStub(channel)
    response = await source.SuggestPatientHomes(
        patientapp_v1_patient_home_query_service_pb2.SuggestPatientHomesRequest(order_by="primary-mirror-patient-homes-token"),
        timeout=10,
    )
    record = MirrorPatientHomesTokenRecord(
        next_page_token=normalize(response.page_info.next_page_token),
        correlation_id=normalize(response.result.correlation_id),
    )
    for sink in (
        MirrorPatientHomesTokenWorkspaceApproval(channel),
        MirrorPatientHomesTokenModelVersionWorkflow(channel),
        MirrorPatientHomesTokenFeatureValueReporting(channel),
    ):
        await sink.forward(record)
