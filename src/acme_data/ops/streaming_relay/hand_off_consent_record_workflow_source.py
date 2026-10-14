"""Hand off consent record workflow source: reads
acme.customers.v1.ConsentRecordWorkflowService/StartConsentRecordWorkflow and hands what it keeps to the sink of its
kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.analytics.v1 import analytics_pb2 as analytics_v1_analytics_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2 as analytics_v1_funnel_calculation_service_pb2
from acme.analytics.v1 import funnel_calculation_service_pb2_grpc as analytics_v1_funnel_calculation_service_pb2_grpc
from acme.analytics.v1 import funnel_workflow_service_pb2 as analytics_v1_funnel_workflow_service_pb2
from acme.analytics.v1 import funnel_workflow_service_pb2_grpc as analytics_v1_funnel_workflow_service_pb2_grpc
from acme.customers.v1 import consent_record_workflow_service_pb2 as customers_v1_consent_record_workflow_service_pb2
from acme.customers.v1 import (
    consent_record_workflow_service_pb2_grpc as customers_v1_consent_record_workflow_service_pb2_grpc,
)
from acme.datahub.v1 import datahub_pb2 as datahub_v1_datahub_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2 as datahub_v1_workspace_workflow_service_pb2
from acme.datahub.v1 import workspace_workflow_service_pb2_grpc as datahub_v1_workspace_workflow_service_pb2_grpc
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2 as modelregistry_v1_registered_model_approval_service_pb2,
)
from acme.modelregistry.v1 import (
    registered_model_approval_service_pb2_grpc as modelregistry_v1_registered_model_approval_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class HandOffConsentRecordWorkflowSourceRecord:
    """What hand_off_consent_record_workflow_source keeps of each StartConsentRecordWorkflow response."""

    source: str
    reference_id: str


class HandOffConsentRecordWorkflowSourceWriter(Protocol):
    """Where hand_off_consent_record_workflow_source hands each record."""

    async def forward(self, record: HandOffConsentRecordWorkflowSourceRecord) -> None: ...


class HandOffConsentRecordWorkflowSourceFunnelWorkflow:
    """Writes records to acme.analytics.v1.FunnelWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_workflow_service_pb2_grpc.FunnelWorkflowServiceStub(channel)

    async def forward(self, record: HandOffConsentRecordWorkflowSourceRecord) -> None:
        await self.stub.RetryFunnelWorkflow(
            analytics_v1_funnel_workflow_service_pb2.RetryFunnelWorkflowRequest(
                details=analytics_v1_funnel_workflow_service_pb2.RetryFunnelWorkflowRequest.Details(step=record.source),
            ),
            timeout=30,
        )


class HandOffConsentRecordWorkflowSourceFunnelCalculation:
    """Sends records to acme.analytics.v1.FunnelCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = analytics_v1_funnel_calculation_service_pb2_grpc.FunnelCalculationServiceStub(channel)

    async def forward(self, record: HandOffConsentRecordWorkflowSourceRecord) -> None:
        await self.stub.CompareFunnelOptions(
            analytics_v1_funnel_calculation_service_pb2.CompareFunnelOptionsRequest(
                funnel=analytics_v1_analytics_pb2.Funnel(name=record.source),
                reason=record.reference_id,
            ),
            timeout=30,
        )


class HandOffConsentRecordWorkflowSourceRegisteredModelApproval:
    """Sends records to acme.modelregistry.v1.RegisteredModelApprovalService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_registered_model_approval_service_pb2_grpc.RegisteredModelApprovalServiceStub(
            channel,
        )

    @retry_transient
    async def forward(self, record: HandOffConsentRecordWorkflowSourceRecord) -> None:
        await self.stub.SubmitRegisteredModel(
            modelregistry_v1_registered_model_approval_service_pb2.SubmitRegisteredModelRequest(
                details=modelregistry_v1_registered_model_approval_service_pb2.SubmitRegisteredModelRequest.Details(
                    comment=record.source,
                ),
            ),
            timeout=30,
        )


class HandOffConsentRecordWorkflowSourceWorkspaceWorkflow:
    """Sends records to acme.datahub.v1.WorkspaceWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_workspace_workflow_service_pb2_grpc.WorkspaceWorkflowServiceStub(channel)

    async def forward(self, record: HandOffConsentRecordWorkflowSourceRecord) -> None:
        await self.stub.CancelWorkspaceWorkflow(
            datahub_v1_workspace_workflow_service_pb2.CancelWorkspaceWorkflowRequest(
                workspace=datahub_v1_datahub_pb2.Workspace(workspace_id=record.reference_id),
            ),
            timeout=30,
        )


async def hand_off_consent_record_workflow_source(channel: grpc.aio.Channel) -> None:
    """Reads acme.customers.v1.ConsentRecordWorkflowService/StartConsentRecordWorkflow and hands what it keeps to
    the sink of its kind.
    """
    upstream = customers_v1_consent_record_workflow_service_pb2_grpc.ConsentRecordWorkflowServiceStub(channel)
    found = await upstream.StartConsentRecordWorkflow(
        customers_v1_consent_record_workflow_service_pb2.StartConsentRecordWorkflowRequest(consent_record_id="primary-hand-off-consent-record-workflow-source"),
        timeout=30,
    )
    item = HandOffConsentRecordWorkflowSourceRecord(
        source=found.consent_record.source,
        reference_id=found.outcome.reference_id,
    )
    await act_on_hand_off_consent_record_workflow_source(channel, "funnel-calculation", item)


async def act_on_hand_off_consent_record_workflow_source(
    channel: grpc.aio.Channel,
    kind: str,
    record: HandOffConsentRecordWorkflowSourceRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "funnel-workflow": lambda: HandOffConsentRecordWorkflowSourceFunnelWorkflow(channel).forward(record),
        "funnel-calculation": lambda: HandOffConsentRecordWorkflowSourceFunnelCalculation(channel).forward(record),
        "registered-model-approval": lambda: HandOffConsentRecordWorkflowSourceRegisteredModelApproval(channel).forward(record),
        "workspace-workflow": lambda: HandOffConsentRecordWorkflowSourceWorkspaceWorkflow(channel).forward(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
